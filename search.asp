<% @language="vbscript" %>
<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' 稿件搜索页
' 说明：原页面依赖 SelectDate.asp 的 IE 日历控件，现改用 HTML5 原生 <input type="date">；
' 原通过 session("Sql") 传递整条 SQL 翻页，现仅保存 WHERE 条件，配合 MySQL LIMIT 分页
' 内容检索：正文（DocContent）已迁移为 HTML 长文本。关键字对标题与正文同时
' 模糊命中，采用双侧空白不敏感匹配——标题/正文与关键字均剔除全部空白后比对，
' 空格数量/全半角/被内联标签切断的差异全部免疫。正文匹配用 doc.DocPlain
' 生成列（STORED，写入 DocContent 时数据库自动重建），查询侧免逐行正则。
' 标题命中的稿件排序优先于正文命中；排序条件随 WHERE 一并存入 Session，
' 保证翻页时结果顺序一致
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim strSql, rs, rsCount, iLoop
Dim iPageNum, iRowsPerPage, totalRecords, totalPages, strWhere, strOrder
Dim kw, kwLike, jzmc, gjdata, docdata, docdataks, docdatajs, tagid
Dim rowId, docTitle, docSubmit, docPlay, docReporter
Dim docTags, rsT, docType
Dim hasAdvanced, optSel
Dim ownUidS, ownExpr, isOwn
Dim extraMap, extraCnt, pageIds, firstId, curId

' 转义单引号，防止用户输入破坏 SQL 结构（MySQL/SQLite 通用写法）
Function SqlStr(s)
    SqlStr = Replace(Trim(s & ""), "'", "''")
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

' 关键字空白剥离：剔除全部空白（含全角空格 U+3000）。
' 旧稿文本中的空格经 Word/HTML 转换后被 <span> 切断、数量不定，
' 双侧（关键字与文本）统一剔除空白后比对，空格数量/类型差异全部免疫。
' 纯字符遍历实现（不依赖 RegExp 对象，降低引擎组件耦合）；
' 仅用于关键字/标题等短串，与 SQL 侧 DocPlain 的剥离口径一致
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

' 正文匹配表达式：经 docplain.asp 自适应——有 DocPlain 生成列用列名（快），
' 手动换库等场景缺列时自动补列，补列失败回退运行时正则（慢但正确）
Function ContentPlainExpr()
    ContentPlainExpr = ContentPlainExprOf()
End Function

' 截断文本并做 HTML 转义
Function CutText(s, n)
    s = CStr(s & "")
    If Len(s) > n Then
        CutText = Server.HTMLEncode(Left(s, n)) & "..."
    Else
        CutText = Server.HTMLEncode(s)
    End If
End Function

' 播出时间显示格式化：该列统一为 datetime 存储，历史数据时间部分恒为 0 点，
' 显示时剥离 0 点时间只留日期（yyyy-mm-dd，零填充）；非 0 点时间原样返回（防御性）
' （与 gjgl.asp 同名函数保持一致）
Function FormatPlayDate(ByVal s)
    Dim dt
    s = Trim(s & "")
    If Not IsDate(s) Then
        FormatPlayDate = s
        Exit Function
    End If
    dt = CDate(s)
    If Hour(dt) = 0 And Minute(dt) = 0 And Second(dt) = 0 Then
        FormatPlayDate = Year(dt) & "-" & Right("0" & Month(dt), 2) & "-" & Right("0" & Day(dt), 2)
    Else
        FormatPlayDate = s
    End If
End Function

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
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

If IsNumeric(Request.QueryString("iPageNum")) Then
    iPageNum = CLng(Request.QueryString("iPageNum"))
Else
    iPageNum = 1
End If
If iPageNum < 1 Then iPageNum = 1

iRowsPerPage = 20

' 构建查询条件：
'   表单提交（ssxs=shi 且非翻页回传）→ 依据表单值生成条件；表单值逐键存入
'   Session("SearchKw") 等纯字符串键，供翻页后表单回显——不用 Dictionary 对象
'   （会话序列化对对象类型不可靠，曾致翻页后搜索框回显偶发丢失）
'   翻页回传（sffy=shi）→ 复用 Session 中的条件、排序与回显键
'   直接访问 → 空条件（WHERE 1=2，沿用"未搜索不显示结果"）并清空回显键
If Request("ssxs") = "shi" And Request("sffy") <> "shi" Then
    Session("SearchKw")        = Trim(Request.Form("keyword") & "")
    Session("SearchJzmc")      = Trim(Request.Form("jzmc") & "")
    Session("SearchDocType")   = Trim(Request.Form("docType") & "")
    Session("SearchTagid")     = Trim(Request.Form("tagid") & "")
    Session("SearchGjdata")    = Trim(Request.Form("gjdata") & "")
    Session("SearchDocdata")   = Trim(Request.Form("docdata") & "")
    Session("SearchDocdataks") = Trim(Request.Form("docdataks") & "")
    Session("SearchDocdatajs") = Trim(Request.Form("docdatajs") & "")

    strWhere = " WHERE 1=1"
    kw = Trim(Session("SearchKw") & "")
    kwLike = SqlLike(StripSpace(kw))
    ' 主搜索：标题与正文同时模糊命中。双侧空白不敏感（关键字与文本均剔除
    ' 全部空白后比对，正文剥离 HTML 标签）——空格数量、全/半角、被内联标签
    ' 切断的差异全部免疫；纯空白关键字视为未输入
    If kwLike <> "" Then strWhere = strWhere & " AND (" & TitlePlainExpr() & " LIKE '%" & kwLike & "%' OR " & ContentPlainExpr() & " LIKE '%" & kwLike & "%')"
    jzmc = SqlStr(Session("SearchJzmc") & "")
    If jzmc <> "" Then strWhere = strWhere & " AND Reporter IN (SELECT id FROM oauser WHERE 用户名='" & jzmc & "')"
    ' 标签筛选：选中的标签须挂在该稿件上（doc_tags 关联子查询；
    ' doc_tags 无 id 列，外层 id 无歧义）
    tagid = Session("SearchTagid") & ""
    If tagid <> "" And IsNumeric(tagid) Then strWhere = strWhere & " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & CLng(tagid) & ")"
    ' 稿件类型筛选：0=全平台（电视） 1=新媒
    tagid = Session("SearchDocType") & ""
    If tagid = "0" Or tagid = "1" Then strWhere = strWhere & " AND d.type=" & tagid
    gjdata = SqlStr(Session("SearchGjdata") & "")
    If gjdata <> "" Then strWhere = strWhere & " AND gjdata='" & gjdata & "'"
    docdata = SqlStr(Session("SearchDocdata") & "")
    If docdata <> "" Then strWhere = strWhere & " AND Docdata LIKE '%" & docdata & "%'"
    docdataks = SqlStr(Session("SearchDocdataks") & "")
    docdatajs = SqlStr(Session("SearchDocdatajs") & "")
    If docdataks <> "" And docdatajs <> "" Then
        strWhere = strWhere & " AND Docdata >= '" & docdataks & "' AND Docdata <= '" & docdatajs & "'"
    End If
    ' 排序：有关键字时标题命中的稿件优先于仅正文命中（判定口径与 WHERE 一致），
    ' 其余按 id 倒序；排序随条件一并保存，翻页复用保证顺序一致
    strOrder = " ORDER BY d.id DESC"
    If kwLike <> "" Then strOrder = " ORDER BY (" & TitlePlainExpr() & " LIKE '%" & kwLike & "%') DESC, d.id DESC"
    Session("SearchWhere") = strWhere
    Session("SearchOrder") = strOrder
ElseIf Request("sffy") = "shi" Then
    ' 翻页回传：条件与排序复用 Session；回显键原样生效
    strWhere = Session("SearchWhere") & ""
    strOrder = Session("SearchOrder") & ""
    If strOrder = "" Then strOrder = " ORDER BY d.id DESC"
Else
    Session("SearchKw") = ""
    Session("SearchJzmc") = ""
    Session("SearchDocType") = ""
    Session("SearchTagid") = ""
    Session("SearchGjdata") = ""
    Session("SearchDocdata") = ""
    Session("SearchDocdataks") = ""
    Session("SearchDocdatajs") = ""
    strWhere = " WHERE 1=2"
    strOrder = " ORDER BY d.id DESC"
    Session("SearchWhere") = strWhere
    Session("SearchOrder") = strOrder
End If

' 翻页回传时 Session 过期会使 strWhere 落空（无 WHERE 全表泄漏），安全兜底为无结果
If Trim(strWhere) = "" Then strWhere = " WHERE 1=2"

' 记者可见范围（全站检索）：所有人都能索引全站稿件；记者对非本人稿件
' （非主记者且绑定表无记录）仅可预览内容——ownFlag 逐行标记归属，决定
' 操作列是「编辑」还是「预览」；编辑/管理员维持全权，无需标记
ownExpr = ""
If Session("jb") = "jz" Then
    ownUidS = Session("user_id") & ""
    If Not IsNumeric(ownUidS) Then ownUidS = "0"
    If ScoreReady() Then
        ownExpr = " OR EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id=" & CLng(ownUidS) & ")"
    End If
End If

' 高级筛选激活标记：任一高级条件非空时，筛选区自动展开并回显
hasAdvanced = False
If (Session("SearchJzmc") & "") <> "" Or (Session("SearchDocType") & "") <> "" Or (Session("SearchTagid") & "") <> "" _
    Or (Session("SearchGjdata") & "") <> "" Or (Session("SearchDocdata") & "") <> "" _
    Or (Session("SearchDocdataks") & "") <> "" Or (Session("SearchDocdatajs") & "") <> "" Then
    hasAdvanced = True
End If

' MySQL 原生分页：COUNT(*) 取总数，LIMIT 偏移,行数 定位当前页。
' 主表别名 d 与列表查询一致——strWhere 中的 d.id（标签筛选）在此才能正确解析
' （doc 与 oauser JOIN 后均有 id 列，不加别名会报 Column 'id' is ambiguous）
strSql = "SELECT COUNT(*) AS cnt FROM doc d" & strWhere
Set rsCount = conn.Execute(strSql)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + iRowsPerPage - 1) \ iRowsPerPage
If totalPages < 1 Then totalPages = 1
If iPageNum > totalPages Then iPageNum = totalPages

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示；
' 记者会话追加 ownFlag 归属标记（主记者或绑定表在列 → 可编辑，否则仅预览），
' EXISTS 走 doc_reporters 主键，逐行开销可忽略
strSql = "SELECT d.*, u.用户名 AS reporterName, d.type+0 AS typeNum"
If ownExpr <> "" Then strSql = strSql & ", (d.Reporter = " & CLng(ownUidS) & ownExpr & ") AS ownFlag"
strSql = strSql & " FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere & strOrder & " LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open strSql, conn, 1, 1

' 合作记者一次性预取（与 gjgl.asp 同款徽章）：绑定表中除主记者（doc.Reporter）
' 外的其余绑定，一条 IN 查询取回，聚合为 doc_id → 名单（已转义）/人数；
' 绑定表缺失（ScoreReady 为 False）或空结果集时跳过——记者列退化为仅主记者
Set extraMap = Server.CreateObject("Scripting.Dictionary")
Set extraCnt = Server.CreateObject("Scripting.Dictionary")
If ScoreReady() And Not rs.EOF Then
    pageIds = ""
    firstId = True
    Do While Not rs.EOF
        If Not firstId Then pageIds = pageIds & ","
        pageIds = pageIds & CLng(rs("id"))
        firstId = False
        rs.MoveNext
    Loop
    Set rsT = conn.Execute("SELECT dr.doc_id, u.用户名 AS rname FROM doc_reporters dr" & _
                           " INNER JOIN oauser u ON u.id = dr.user_id" & _
                           " INNER JOIN doc d ON d.id = dr.doc_id" & _
                           " WHERE dr.doc_id IN (" & pageIds & ") AND dr.user_id <> d.Reporter" & _
                           " ORDER BY dr.doc_id, dr.user_id")
    Do While Not rsT.EOF
        curId = CLng(rsT("doc_id"))
        If extraMap.Exists(curId) Then
            extraMap(curId) = extraMap(curId) & "、" & Server.HTMLEncode(rsT("rname") & "")
            extraCnt(curId) = extraCnt(curId) + 1
        Else
            extraMap(curId) = Server.HTMLEncode(rsT("rname") & "")
            extraCnt(curId) = 1
        End If
        rsT.MoveNext
    Loop
    rsT.Close
    Set rsT = Nothing
    rs.MoveFirst
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "稿件搜索" %>
<!--#include file="pagehead.asp"-->
<script>
const goPage = (base) => {
  const input = document.getElementById('pgnum');
  let v = parseInt(input.value, 10);
  let max = parseInt(input.getAttribute('data-max'), 10);
  if (isNaN(v) || v < 1) { v = 1; }
  if (isNaN(max) || max < 1) { max = 1; }
  if (v > max) { v = max; }
  showPageLoading('正在加载…');
  location.href = base + v;
};
</script>
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">稿件搜索</h1>

    <form action="search.asp?ssxs=shi" method="post" onsubmit="if (!jcDoc()) return false; showPageLoading('正在检索…');">
      <div class="box">
        <!-- 主搜索：标题 / 正文内容模糊搜索（正文已迁移为 HTML 长文本，支持 LIKE 命中） -->
        <div class="field has-addons">
          <div class="control is-expanded">
            <input class="input is-medium" type="text" name="keyword" value="<%=Server.HTMLEncode(Session("SearchKw") & "")%>" placeholder="输入关键字，搜索稿件标题或正文内容">
          </div>
          <div class="control">
            <button class="button is-link is-medium" type="submit"><span class="icon is-small"><i data-lucide="search"></i></span><span>搜索</span></button>
          </div>
        </div>

        <!-- 检索范围提示：记者限定为本人上稿与参与合作的稿件（与列表页口径一致），编辑/管理员为全站 -->
        <div class="is-flex is-align-items-center mb-1">
          <span class="icon is-small has-text-grey mr-1"><i data-lucide="scan-search"></i></span>
          <span class="is-size-7 has-text-grey mr-1">检索范围：</span>
          <%If Session("jb") = "jz" Then%>
          <span class="tag is-info is-light">全站稿件 · 本人稿件可编辑，他人稿件仅可预览</span>
          <%Else%>
          <span class="tag is-info is-light">全站全部稿件</span>
          <%End If%>
        </div>

        <!-- 高级筛选：记者 / 类型 / 标签 / 日期条件，默认折叠（原生 details 元素，无需 JS）；
              任一高级条件生效时自动展开，翻页后保持回显 -->
        <details class="mt-3"<%If hasAdvanced Then%> open<%End If%>>
          <summary class="has-text-link is-unselectable" style="cursor:pointer;">高级筛选</summary>
          <div class="columns is-multiline is-mobile mt-2">
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">记者名称</label>
              <div class="control"><input class="input is-small" type="text" name="jzmc" value="<%=Server.HTMLEncode(Session("SearchJzmc") & "")%>"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">稿件类型</label>
              <div class="control select is-small" style="width:100%;">
                <select name="docType" style="width:100%;">
                  <option value=""<%If (Session("SearchDocType") & "") = "" Then%> selected<%End If%>>全部</option>
                  <option value="0"<%If (Session("SearchDocType") & "") = "0" Then%> selected<%End If%>>全平台（电视）</option>
                  <option value="1"<%If (Session("SearchDocType") & "") = "1" Then%> selected<%End If%>>新媒</option>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">标签</label>
              <div class="control select is-small" style="width:100%;">
                <select name="tagid" style="width:100%;">
                  <option value=""<%If (Session("SearchTagid") & "") = "" Then%> selected<%End If%>>全部</option>
<%
' 全站标签供下拉筛选（选中态回显：与会话回显键 tagid 一致时加 selected）
Set rsT = conn.Execute("SELECT id, name FROM tags ORDER BY id ASC")
Do While Not rsT.EOF
    optSel = ""
    If (Session("SearchTagid") & "") = CStr(CLng(rsT("id"))) Then optSel = " selected"
    Response.Write "<option value=""" & CLng(rsT("id")) & """" & optSel & ">" & Server.HTMLEncode(rsT("name") & "") & "</option>"
    rsT.MoveNext
Loop
rsT.Close
Set rsT = Nothing
%>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">播出时间</label>
              <div class="control"><input class="input is-small" type="date" name="gjdata" value="<%=Server.HTMLEncode(Session("SearchGjdata") & "")%>"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">提交时间</label>
              <div class="control"><input class="input is-small" type="date" name="docdata" value="<%=Server.HTMLEncode(Session("SearchDocdata") & "")%>"></div>
            </div>
          </div>
          <div class="column is-6">
            <div class="field">
              <label class="label is-small">提交时间段</label>
              <div class="control is-flex is-align-items-center">
                <input class="input is-small" type="date" name="docdataks" id="docdataks" value="<%=Server.HTMLEncode(Session("SearchDocdataks") & "")%>">
                <span class="mx-2">--</span>
                <input class="input is-small" type="date" name="docdatajs" id="docdatajs" value="<%=Server.HTMLEncode(Session("SearchDocdatajs") & "")%>">
              </div>
            </div>
          </div>
          </div>
          <div class="field is-grouped">
            <div class="control"><button class="button is-link" type="submit">应用筛选</button></div>
            <div class="control"><button class="button" type="reset">重置条件</button></div>
          </div>
        </details>
      </div>
    </form>

    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
    <thead>
    <tr>
      <th>记录号</th>
      <th>稿件标题</th>
      <th>类型</th>
      <th>标签</th>
      <th>记者</th>
      <th>播出时间</th>
      <th>提交时间</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    iLoop = 1
    Do While (Not rs.EOF) And (iLoop <= iRowsPerPage)
        rowId       = rs("id")
        docTitle    = rs("DocTitle") & ""
        docSubmit   = rs("Docdata") & ""
        docPlay     = FormatPlayDate(rs("gjdata") & "")
        docReporter = rs("reporterName") & ""
        If docReporter = "" Then docReporter = "未知记者"
        ' 稿件类型：0=全平台（电视） 1=新媒（历史行 NULL 视为全平台）
        docType = rs("typeNum") & ""
        If docType = "" Then
            docType = 0
        Else
            docType = CLng(docType)
        End If
        If docType <> 0 And docType <> 1 Then docType = 0
    %>
    <tr>
      <td><%=rowId%></td>
      <td title="<%=Server.HTMLEncode(docTitle)%>"><%=CutText(docTitle, 20)%></td>
      <td><%If docType = 1 Then%><span class="tag is-warning is-light">新媒</span><%Else%><span class="tag is-info is-light">全平台</span><%End If%></td>
      <td><%
          ' 标签：每行单独小查询取回（避免主查询 JOIN 撑爆分页行数）
          docTags = ""
          Set rsT = conn.Execute("SELECT t.name, t.color FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id=" & CLng(rowId) & " ORDER BY t.id")
          Do While Not rsT.EOF
              docTags = docTags & "<span class=""tag"" style=""background:" & TagColor(rsT("color")) & """>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
              rsT.MoveNext
          Loop
          rsT.Close
          Set rsT = Nothing
          Response.Write docTags
      %></td>
      <td><%=CutText(docReporter, 20)%><%
          ' 合作记者数字徽章（与 gjgl.asp 同款）：悬停显示名单
          If extraCnt.Exists(CLng(rowId)) Then
              Response.Write " <span class=""tag has-icon is-link is-light"" title=""合作记者：" & extraMap(CLng(rowId)) & """><i data-lucide=""users""></i>+" & extraCnt(CLng(rowId)) & "</span>"
          End If
      %></td>
      <td><%=CutText(docPlay, 20)%></td>
      <td><%=CutText(docSubmit, 20)%></td>
      <td>
        <%If Session("jb") = "jz" Then%>
            <%If ownExpr = "" Then
                ' 绑定表缺失兜底：仅主记者本人可编辑
                isOwn = (rs("Reporter") & "" = ownUidS)
              Else
                isOwn = (rs("ownFlag") & "" = "1")
              End If
              If isOwn Then%>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
            <%Else%>
        <button type="button" class="button is-small is-info is-light" data-t="<%=Server.HTMLEncode(docTitle)%>" onclick="pvOpen(<%=rowId%>, this.getAttribute('data-t'));">
          <span class="icon is-small"><i data-lucide="eye"></i></span><span>预览</span>
        </button>
            <%End If%>
        <%Else%>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
        <%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
        <a class="button is-small is-danger is-light" href="deldoc.asp?id=<%=rowId%>" data-confirm="确定删除该稿件吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
        <%End If%>
        <%End If%>
      </td>
    </tr>
    <%
        iLoop = iLoop + 1
        rs.MoveNext
    Loop
    %>
    </tbody>
    </table>
    </div>
    <%
    ShowNavBar()
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
    %>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
<!-- 只读预览浮窗（借鉴计分页预览）：记者查看非本人稿件内容；
     sandbox 置空禁用脚本，正文任何脚本均不可执行 -->
<div class="modal" id="pvModal">
  <div class="modal-background" onclick="pvClose();"></div>
  <div class="modal-card">
    <header class="modal-card-head">
      <p class="modal-card-title is-size-6" id="pvTitle">稿件预览</p>
      <button type="button" class="delete" aria-label="关闭" onclick="pvClose();"></button>
    </header>
    <section class="modal-card-body p-0">
      <div class="notification is-info is-light py-1 px-3 mb-0 is-size-7">当前为只读预览：该稿件非本人上稿或参与合作，仅可查看内容，不能修改。</div>
      <iframe id="pvFrame" class="preview-frame" title="稿件内容预览" sandbox=""></iframe>
    </section>
  </div>
</div>
<script>
const pvOpen = (id, t) => {
  const m = document.getElementById('pvModal');
  document.getElementById('pvTitle').textContent = t || ('稿件 #' + id);
  document.getElementById('pvFrame').src = 'docpreview.asp?id=' + id;
  m.classList.add('is-active');
};
const pvClose = () => {
  const m = document.getElementById('pvModal');
  m.classList.remove('is-active');
  document.getElementById('pvFrame').src = 'about:blank';
};
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { pvClose(); } });
</script>
<script>
const jcDoc = () => {
  const ks = document.getElementById('docdataks').value;
  const js = document.getElementById('docdatajs').value;
  if ((ks !== '' || js !== '') && (ks === '' || js === '')) {
    uiToast('提交时间段的起止日期必须同时填写', 'is-danger');
    return false;
  }
  return true;
};
</script>
</body>
</html>
<%
' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    base = "search.asp?sffy=shi&iPageNum="
    Response.Write "<nav class=""level""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & base & "1"">首页</a><a class=""button is-small"" href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>
