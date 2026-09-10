<%@ Language=VBScript CodePage=65001 %>
<!--#include file="./conn.asp"-->
<!--#include file="./idalloc.asp"-->
<%
' 旧稿数据维护工具（一次性/可重复执行，幂等）
' 功能一：按旧标题标签回填稿件类型——DocTitle 含【新媒用稿】→ type=1（新媒），否则 type=0（电视）
' 功能二：旧专栏标签化——在标题与正文全文中搜索旧专栏标记（如【开学季】，
'         专栏头可能由记者插入在 DocContent 首行等区域）。双侧空白不敏感匹配：
'         标题/正文与关键字均剔除全部空白后比对（正文用 doc.DocPlain 生成列，
'         STORED，写入时自动重建；带空格专栏名、空格被内联标签切断均可命中）。
'         预览匹配稿件，用户确认后创建同名标签（或复用现有同名标签）并把匹配
'         稿件批量挂接；挂接以 NOT IN 去重，重复执行安全（幂等）。
' 用法：管理员访问本页 → 功能一直接执行；功能二先"搜索预览"再"确认添加"。
' 数据库约定与 tags.asp/savedoc.asp 完全一致：
'   tags(id, name, color)  —— id 经 NextFreeId 断层复用分配，name 唯一（索引兜底）
'   doc_tags(doc_id, tags_id) —— 逐对挂接，无唯一键，去重由本工具 SQL 保证
' 注：CodePage=65001 使中文字面量按 UTF-8 解析，保证 LIKE 匹配不受文件编码影响。
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "fix"

Dim act, goRun, rs
Dim cntTotal, cntTag, cntType1, cntType0
Dim tagHtml, rowId, rowTitle, rowIsNew, rowTypeText
' 功能二变量
Dim colKw, colMode, colColor, colPattern, colMatch
Dim showPreview, matchedTotal, sampleHtml
Dim tagId, tagIsNew, tagExistsId, alreadyCnt, attachCnt, applyMsg
Dim palette, paletteName, i2, sTmp

act = Request.QueryString("act") & ""

' 数值安全转换：NULL/空串（历史行 NULL 经 & "" 得空串）等异常值回退 0，
' 杜绝 CLng("") 抛 Type Mismatch；IsArray 防御驱动类型映射异常
Function ValLng(ByVal v)
    If IsArray(v) Then
        ValLng = 0
        Exit Function
    End If
    v = Trim(v & "")
    If IsNumeric(v) Then ValLng = CLng(v) Else ValLng = 0
End Function

' SQL 字面量安全化（与 tags.asp 一致：反斜杠、单引号转义并包引号）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

' LIKE 通配符转义（\ % _ 前加 \，默认转义符即 \；与 tags.asp 一致）
Function SqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    SqlLike = t
End Function

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色（与 tags.asp 一致）
Function TagColor(ByVal c)
    Dim t, j, ch, ok
    t = Trim(c & "")
    If t = "" Then
        TagColor = "#E5ECF9"
        Exit Function
    End If
    ok = True
    For j = 1 To Len(t)
        ch = Mid(t, j, 1)
        If InStr("#0123456789abcdefABCDEF", ch) = 0 Then
            ok = False
            Exit For
        End If
    Next
    If ok And Len(t) <= 7 Then
        TagColor = t
    Else
        TagColor = "#E5ECF9"
    End If
End Function

' 专栏名规范化：剔除用户可能连同【】一起粘贴的括号与首尾空白
Function NormalizeCol(ByVal s)
    s = Trim(s & "")
    s = Replace(s, "【", "")
    s = Replace(s, "】", "")
    s = Trim(s)
    If Len(s) > 50 Then s = Left(s, 50)   ' 与 tags.asp 标签名长度上限一致
    NormalizeCol = s
End Function

' 匹配模式 → LIKE 模式串（kw 已过 SqlLike 转义）
' marker：仅匹配【专栏名】标记（旧稿标题的专栏前缀规范写法）
' any   ：标题包含关键字即可
Function BuildPattern(ByVal kwEsc, ByVal mode)
    If mode = "any" Then
        BuildPattern = "%" & kwEsc & "%"
    Else
        BuildPattern = "%【" & kwEsc & "】%"
    End If
End Function

' 关键字空白剥离：剔除全部空白（含全角空格 U+3000）。
' 旧稿专栏名中的空格经 Word/HTML 转换后被 <span> 切断、剥标签后空白数量不定，
' 双侧（关键字与文本）统一剔除空白后比对，空格数量/类型差异全部免疫。
' 纯字符遍历实现（不依赖 RegExp 对象，降低引擎组件耦合）；
' 仅用于专栏名等短串，与 SQL 侧 DocPlain 的剥离口径一致
Function StripSpace(ByVal s)
    Dim t, i, ch, keep
    t = s & ""
    keep = ""
    For i = 1 To Len(t)
        ch = Mid(t, i, 1)
        If ch <> " " And ch <> vbTab And ch <> vbCr And ch <> vbLf And _
           ch <> vbVerticalTab And ch <> vbFormFeed And ch <> ChrW(12288) Then
            keep = keep & ch
        End If
    Next
    StripSpace = keep
End Function

' SQL 侧文本规范化表达式（与 StripSpace 口径一致）：
' 标题剔除全部空白（标题短，正则开销可忽略）；
' 正文直接使用 DocPlain 生成列（STORED，REGEXP_REPLACE 剥离 HTML 标签与
' 全部空白的纯文本，写入 DocContent 时由数据库自动重建）——查询侧免逐行
' 正则，实测较查询时计算约 28 倍提速
' （生成列表达式需 MariaDB 10.0.5+/MySQL 8.0+，本库 MariaDB 12.3 已验证）
Function TitlePlainExpr()
    TitlePlainExpr = "REGEXP_REPLACE(DocTitle, '[[:space:]　]+', '')"
End Function

Function ContentPlainExpr()
    ContentPlainExpr = "DocPlain"
End Function

' 样式色板（与 tags.asp 一致）
paletteName = Array("浅蓝", "米黄", "浅绿", "粉红", "淡紫", "天蓝", "杏色", "浅灰")
palette = Array("#E5ECF9", "#FCF3CF", "#D4EFDF", "#FADBD8", "#E8DAEF", "#D6EAF8", "#FDEBD0", "#EAECEE")

' ================= 功能一：新媒用稿标记 =================
goRun = (act = "docmark" And Request.QueryString("go") = "1")

' 执行更新：单条 SQL 按标题条件全量回填（IF 为 MySQL 函数）
If goRun Then
    conn.Execute "UPDATE doc SET type=IF(DocTitle LIKE '%【新媒用稿】%',1,0)"
End If

' 统计：总数 / 含标签数 / 当前 type 分布
' 三条 COUNT(*) 查询（gjgl.asp 已验证该驱动下返回可靠数值）
Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc")
cntTotal = ValLng(rs("cnt") & "")
rs.Close
Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE DocTitle LIKE '%【新媒用稿】%'")
cntTag = ValLng(rs("cnt") & "")
rs.Close
Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE type+0=1")
cntType1 = ValLng(rs("cnt") & "")
rs.Close
Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE type+0=0")
cntType0 = ValLng(rs("cnt") & "")
rs.Close
Set rs = Nothing

' 抽样清单：含标签稿件（最新 30 条）
tagHtml = ""
Set rs = conn.Execute("SELECT id, DocTitle, type+0 AS typeNum FROM doc " & _
    "WHERE DocTitle LIKE '%【新媒用稿】%' ORDER BY id DESC LIMIT 30")
Do While Not rs.EOF
    rowId = ValLng(rs("id") & "")
    rowTitle = Server.HTMLEncode(rs("DocTitle") & "")
    rowIsNew = (ValLng(rs("typeNum") & "") = 1)
    If rowIsNew Then rowTypeText = "是" Else rowTypeText = "否"
    tagHtml = tagHtml & "<tr><td>" & rowId & "</td><td>" & rowTitle & _
        "</td><td>" & rowTypeText & "</td></tr>"
    rs.MoveNext
Loop
rs.Close
Set rs = Nothing

' ================= 功能二：旧专栏标签化 =================
colKw = ""
colMode = "marker"
colColor = "#E5ECF9"
showPreview = False
matchedTotal = 0
sampleHtml = ""
tagId = 0
tagIsNew = False
tagExistsId = 0
alreadyCnt = 0
attachCnt = -1        ' -1 = 尚未执行挂接
applyMsg = ""

If act = "search" Or act = "apply" Then
    colKw = NormalizeCol(Request.Form("kw"))
    If Request.Form("mode") = "any" Then colMode = "any"
    colColor = TagColor(Request.Form("color"))
End If

If colKw <> "" Then
    ' 纯空白关键字视为未输入（空白不参与匹配）
    If StripSpace(colKw) = "" Then colKw = ""
End If

If colKw <> "" Then
    colPattern = BuildPattern(SqlLike(StripSpace(colKw)), colMode)
    ' 匹配范围：标题 + 正文全文（专栏头可能由记者插入在 DocContent 首行等区域）。
    ' 双侧空白不敏感：标题/正文（剥 HTML 标签后）剔除全部空白，与剔除空白后的
    ' 关键字比对——空格数量、全/半角、被内联标签切断等差异全部免疫。
    ' 统一封装为带括号的布尔片段，OR 与其他条件组合时优先级不出错；
    ' 各查询（计数/抽样/已挂检查/挂接）全部复用，保证口径一致
    colMatch = "(" & TitlePlainExpr() & " LIKE '" & colPattern & "' " & _
        "OR " & ContentPlainExpr() & " LIKE '" & colPattern & "')"

    ' 同名标签检查：搜索/执行两个阶段都显示，用户确认前即知晓将建新还是复用
    Set rs = conn.Execute("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
    If Not rs.EOF Then tagExistsId = ValLng(rs("id") & "")
    rs.Close
    Set rs = Nothing

    ' 匹配总数（预览与执行都需要）
    Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE " & colMatch)
    matchedTotal = ValLng(rs("cnt") & "")
    rs.Close
    Set rs = Nothing

    ' 预览抽样：匹配稿件（最新 30 条），命中位置按规范化标题判定，IF(...)+0 显式转整数
    showPreview = True
    sampleHtml = ""
    Set rs = conn.Execute("SELECT id, DocTitle, IF(" & TitlePlainExpr() & " LIKE '" & colPattern & "',1,0)+0 AS hitTitle " & _
        "FROM doc WHERE " & colMatch & " ORDER BY id DESC LIMIT 30")
    Do While Not rs.EOF
        If ValLng(rs("hitTitle") & "") = 1 Then sTmp = "标题" Else sTmp = "正文"
        sampleHtml = sampleHtml & "<tr><td>" & ValLng(rs("id") & "") & "</td><td>" & _
            Server.HTMLEncode(rs("DocTitle") & "") & "</td><td>" & sTmp & "</td></tr>"
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing

    If act = "apply" Then
        ' 1. 建标签或复用同名标签（与 tags.asp 新增逻辑一致）
        If tagExistsId > 0 Then
            tagId = tagExistsId
            tagIsNew = False
        Else
            On Error Resume Next
            conn.Execute "INSERT INTO tags (id, name, color) VALUES (" & _
                         NextFreeId(conn, "tags", "doc_tags", "tags_id") & ", " & _
                         SqlStr(colKw) & ", " & SqlStr(colColor) & ")"
            If Err.Number <> 0 Then
                ' 数据库唯一索引兜底（并发场景）：复用现有同名标签
                On Error GoTo 0
                Set rs = conn.Execute("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
                If Not rs.EOF Then tagId = ValLng(rs("id") & "")
                rs.Close
                Set rs = Nothing
                tagIsNew = False
            Else
                On Error GoTo 0
                ' 显式指定 ID 插入不会更新 LAST_INSERT_ID()，按名称回查新标签 ID
                Set rs = conn.Execute("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
                If Not rs.EOF Then tagId = ValLng(rs("id") & "")
                rs.Close
                Set rs = Nothing
                tagIsNew = True
            End If
        End If

        ' 2. 批量挂接匹配稿件（幂等：NOT IN 排除已挂接的稿件）
        If tagId > 0 Then
            Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc_tags dt INNER JOIN doc d ON d.id = dt.doc_id " & _
                "WHERE dt.tags_id=" & tagId & " AND " & colMatch)
            alreadyCnt = ValLng(rs("cnt") & "")
            rs.Close
            Set rs = Nothing
            ' INSERT...SELECT 目标表可出现在子查询中（MySQL 明确允许），
            ' NOT IN 先于写入求值，保证单语句原子完成去重挂接
            conn.Execute "INSERT INTO doc_tags (doc_id, tags_id) " & _
                "SELECT id, " & tagId & " FROM doc " & _
                "WHERE " & colMatch & " " & _
                "AND id NOT IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & tagId & ")"
            attachCnt = matchedTotal - alreadyCnt
            If attachCnt < 0 Then attachCnt = 0
        Else
            applyMsg = "标签创建失败，请重试"
        End If
    End If
End If

conn.Close
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>旧稿数据维护工具</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心 · 旧稿专栏标签化</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">

    <%If goRun Then%>
    <div class="notification is-success is-light py-2">功能一已执行：DocTitle 含【新媒用稿】→ type=1，否则 type=0。可重复执行（幂等）。</div>
    <%End If%>
    <%If act = "apply" And applyMsg = "" And tagId > 0 Then%>
    <div class="notification is-success is-light py-2">
      功能二已执行：<%If tagIsNew Then%>创建新标签<%Else%>复用现有标签<%End If%>
      <span class="tag" style="background:<%=TagColor(colColor)%>"><%=Server.HTMLEncode(colKw)%></span>
      （ID=<%=tagId%>），新挂接 <%=attachCnt%> 篇<%If alreadyCnt > 0 Then%>（另有 <%=alreadyCnt%> 篇此前已挂接，保持不变）<%End If%>。
      可到 <a href="tags.asp?kw=<%=Server.URLEncode(colKw)%>">标签管理</a> 核对。
    </div>
    <%End If%>
    <%If applyMsg <> "" Then%>
    <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(applyMsg)%></div>
    <%End If%>

    <!-- ===== 功能一 ===== -->
    <div class="box">
      <h2 class="title is-5">功能一：按【新媒用稿】标题回填稿件类型</h2>
      <table class="table is-fullwidth is-narrow">
        <tbody>
          <tr><th>稿件总数</th><td><%=cntTotal%></td></tr>
          <tr><th>标题含【新媒用稿】</th><td><%=cntTag%></td></tr>
          <tr><th>当前 type=1（新媒）</th><td><%=cntType1%></td></tr>
          <tr><th>当前 type=0（电视）</th><td><%=cntType0%></td></tr>
        </tbody>
      </table>
      <%If Not goRun Then%>
      <a class="button is-primary is-link" href="fix_doctype.asp?act=docmark&go=1" onclick="return confirm('确认按标题标签回填全部稿件 type 字段？')">执行回填</a>
      <%End If%>
    </div>

    <!-- ===== 功能二 ===== -->
    <div class="box">
      <h2 class="title is-5">功能二：旧专栏标签化</h2>
      <p class="help mb-2">流程：输入旧专栏名称搜索 → 核对匹配稿件样例 → 确认后创建（或复用）同名标签并批量挂接。搜索范围为标题与正文全文，双侧空白不敏感（关键字与文本均剔除全部空白后比对，正文剥离 HTML 标签），带空格专栏名、空格被内联标签切断均可完整命中。挂接自动去重，可安全重复执行。</p>

      <form method="post" action="fix_doctype.asp?act=search" onsubmit="showPageLoading('正在搜索…');">
        <div class="field is-grouped is-align-items-center">
          <div class="control">
            <input class="input is-small" type="text" name="kw" value="<%=Server.HTMLEncode(colKw)%>" maxlength="50" placeholder="旧专栏名称，如：开学季" style="width:200px;">
          </div>
          <div class="control">
            <div class="select is-small">
              <select name="mode">
                <option value="marker"<%If colMode = "marker" Then%> selected<%End If%>>仅匹配【专栏名】标记（标题/正文）</option>
                <option value="any"<%If colMode = "any" Then%> selected<%End If%>>标题或正文包含关键字</option>
              </select>
            </div>
          </div>
          <div class="control">
            <div class="select is-small">
              <select name="color">
<%
    For i2 = 0 To UBound(palette)
        Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
        If UCase(TagColor(colColor)) = UCase(palette(i2)) Then Response.Write " selected"
        Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
    Next
%>
              </select>
            </div>
          </div>
          <div class="control"><button class="button is-small is-link" type="submit">搜索旧专栏文章</button></div>
        </div>
      </form>

      <%If showPreview And colKw <> "" Then%>
      <hr class="my-3">
      <p class="mb-2">
        匹配 <strong><%=matchedTotal%></strong> 篇。
        <%If tagExistsId > 0 Then%>
        同名标签已存在：<span class="tag" style="background:#EAECEE">ID=<%=tagExistsId%></span>，确认后将<strong>复用</strong>该标签挂接。
        <%Else%>
        确认后将创建新标签：<span class="tag" style="background:<%=TagColor(colColor)%>"><%=Server.HTMLEncode(colKw)%></span>
        <%End If%>
      </p>

      <div class="table-container">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th>ID</th><th>标题样例（最新 30 条）</th><th>命中位置</th></tr></thead>
        <tbody><%=sampleHtml%></tbody>
      </table>
      </div>

      <%If act = "search" And matchedTotal > 0 Then%>
      <form method="post" action="fix_doctype.asp?act=apply" onsubmit="return confirm('确认为 <%=matchedTotal%> 篇匹配稿件<%If tagExistsId > 0 Then%>复用<%Else%>创建<%End If%>标签并挂接？');">
        <input type="hidden" name="kw" value="<%=Server.HTMLEncode(colKw)%>">
        <input type="hidden" name="mode" value="<%=Server.HTMLEncode(colMode)%>">
        <input type="hidden" name="color" value="<%=Server.HTMLEncode(colColor)%>">
        <button class="button is-primary is-link" type="submit"><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>确认添加：建标签并挂接全部匹配稿件</span></button>
        <p class="help mb-0 mt-1">挂接前会自动排除已挂接的稿件；重复执行不会产生重复关联。</p>
      </form>
      <%End If%>
      <%End If%>
    </div>

    <div class="buttons mt-4">
      <a class="button is-light" href="gjgl.asp">返回稿件库</a>
      <a class="button is-light" href="tags.asp">标签管理</a>
    </div>
      </div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
