<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' 稿件编辑页
' 编辑器：WangEditor-Next（标准 JS 版本），正文以 HTML 形式存入 doc.DocContent。
' 旧版 WebOffice ActiveX 控件已彻底移除。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim id, docTitle, docReporter, docReporterName, docGjdata, docContent
Dim docType, docSubmit
Dim docStatus, docStatusText, docModder, docModderName, docModtime
Dim docTagMap, rsAllTags, hasTags, tagJs, tagSelJs
Dim strSql, rs, rs1
Dim ownUid, ownOk
Dim repList, rsScore, repJs, initJs, scoreJs, uidTmp, isEditorUi
Dim rsRepAll, mainUid
Dim baseVer, collabOn, revListHtml, lockHtml

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
' （color 进 style 属性，必须杜绝引号/特殊字符破坏 HTML）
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

' JS 字符串字面量转义（\ 与 " 加倍、换行转 \r\n 保留语义、< 转义防闭合脚本块），用于向内联脚本输出数据
Function JsStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, """", "\""")
    t = Replace(t, "<", "\u003C")   ' 防 </script> 提前闭合脚本块（输出至内联 JS 时）
    t = Replace(t, Chr(13), "\r")
    t = Replace(t, Chr(10), "\n")
    JsStr = """" & t & """"
End Function

' ID 格式守卫：仅接受纯数字（1-9 位）；空参数返回 0（= 新建语义），
' 含字母等非法格式（如 1913k）或超长（溢出防护）返回 -1，由调用方按
' 「记录不存在」跳转 notfound 页——不再静默归零进入新建页（防误跳转与误写）。
' 【09-24 约束解除】VBScript.RegExp 为引擎原生（Go RE2），锚定模式
' ^[0-9]{1,9}$ 与原纯字符扫描逐边界等价（探针 12 例）
Function DocIdLng(ByVal s)
    Dim t, re
    t = Trim(s & "")
    DocIdLng = 0
    If t = "" Then Exit Function
    Set re = Crt("VBScript.RegExp")
    re.Pattern = "^[0-9]{1,9}$"
    If re.Test(t) Then
        DocIdLng = CLng(t)
    Else
        DocIdLng = -1
    End If
    Set re = Nothing
End Function

id = DocIdLng(Request.QueryString("id"))
If id = -1 Then
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    Response.Redirect "notfound.asp?t=doc"
    Response.End
End If

' 【G3DB 迁移】本页只读查询全部为字面 SQL（id 经 DocIdLng 纯数字守卫，无注入面），
' 统一经 Q() 下发：G3DB 优先、失败回退 ADODB，SQL 文本两路完全一致零差异；
' DATE_FORMAT 串化保留——G3DB 下同为 MySQL 层函数，输出不变
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then Set r = conn.Execute(sql)
    Set Q = r
End Function

' 归属校验（读端）移至绑定数据加载之后统一判定：
' 记者（jz）可编辑「绑定表中有记录」或「主记者=本人」的稿件（见下方 ownOk 判定），
' 越权访问他人稿件直接回稿件库（bj/admin 不限）

' 新建时的默认值
docTitle = ""
' 稿件类型：type 0=标准稿件 1=新媒，默认标准
docType = 0
' doc.Reporter 为 Int，登记记者的用户ID（关联 oauser.id）
docReporter = Session("user_id") & ""
If Not IsNumeric(docReporter) Then docReporter = "0"
docReporterName = Session("user") & ""
docGjdata = Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)
docContent = ""
' 审稿状态：status 0=未审 1=通过 2=不通过；modder 为审稿人用户ID；modtime 为审稿日期
docStatus = 0
docStatusText = "未审"
docModder = ""
docModderName = ""
docModtime = ""
' 标签：docTagMap 记录当前稿件已挂标签ID；hasTags 标记全站是否有可选标签
Set docTagMap = Crt("Scripting.Dictionary")
hasTags = False

If id <> 0 Then
    ' 仅查询元数据列，正文（DocContent）单独查询（见下）
    ' status+0 / type+0 显式转整数返回，规避驱动对原始列的布尔/位类型映射
    ' ver 为乐观锁版本号（协作层），随查询一并读出作为本次编辑基线
    ' 【时区适配】DATETIME 列 SQL 端 DATE_FORMAT 字符串化：引擎配置非 UTC 时区时
    ' ADODB 把 DATETIME 字面量按 UTC 解释、读出转本地（+8h 且跨日）；字符串直达
    ' 零偏移，VB 端 FmtDate 系对 ISO 字符串解析正确
    strSql = "SELECT DocTitle, Reporter, DATE_FORMAT(gjdata, '%Y-%m-%d %H:%i:%s') AS gjdata, DATE_FORMAT(Docdata, '%Y-%m-%d %H:%i:%s') AS Docdata, type+0 AS typeNum, status+0 AS statusNum, modder, DATE_FORMAT(modtime, '%Y-%m-%d %H:%i:%s') AS modtime, ver FROM doc WHERE id=" & id
    Set rs = Q(strSql)
    If rs.EOF Then
        ' 记录不存在：统一跳转提示页（不再裸文本输出到空白页）
        rs.Close
        Set rs = Nothing
        If g3Ready Then
            g3.Close
            Set g3 = Nothing
        End If
        conn.Close
        Set conn = Nothing
        Response.Redirect "notfound.asp?t=doc"
        Response.End
    End If
    docTitle    = rs("DocTitle") & ""
    docReporter = rs("Reporter") & ""
    If Not IsNumeric(docReporter) Then docReporter = "0"
    docGjdata   = FmtDate(rs("gjdata"))
    docSubmit   = FmtDateTime(rs("Docdata"))
    docType     = rs("typeNum") & ""
    If docType = "" Then
        docType = 0
    Else
        docType = CLng(docType)
    End If
    If docType <> 0 And docType <> 1 Then docType = 0
    docStatus   = rs("statusNum") & ""
    ' 【引擎规避 2.3.22】块 If 内的双分支单行 If/Then/Else 会损坏编译器块栈，改块状
    If docStatus = "" Then
        docStatus = 0
    Else
        docStatus = CLng(docStatus)
    End If
    docModder   = rs("modder") & ""
    docModtime  = FmtDate(rs("modtime"))
    ' 乐观锁基线：本次编辑开始时的版本号（保存时与库内版本比对）
    If IsNumeric(rs("ver") & "") Then
        baseVer = CLng(rs("ver") & "")
    Else
        baseVer = 0
    End If
    rs.Close
    Set rs = Nothing

    ' 单独按列名读取既有正文（DocContent 为 LONGTEXT，存 HTML），
    ' 与元数据分次查询，避免长字段与短列混查时的游标问题。
    ' 取值采用与上面元数据一致的 rs("col") & "" 直接赋值方式（值上下文，
    ' 默认属性解引用返回字段值，ADO 对 LONGTEXT 会整体返回内容）。
    ' 切勿用 Set x = rs("col") 或把 rs("col") 作为过程实参——那会触发
    ' VBScript "Object required" 求值陷阱（与 BinaryWrite rs("col").Value 同源）。
    Set rs = Q("SELECT DocContent FROM doc WHERE id=" & id)
    If Not rs.EOF Then docContent = rs("DocContent") & ""
    rs.Close
    Set rs = Nothing

    ' 读取当前稿件已挂标签ID集合（doc_tags 关联表）
    ' 标签分类列（tags.kind）自愈：失败不缓存，下一请求重试
    Set rs = Q("SELECT tags_id FROM doc_tags WHERE doc_id=" & id)
    Do While Not rs.EOF
        docTagMap(CLng(rs("tags_id"))) = True
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
End If

' 记者显示名解析：doc.Reporter 存用户ID，按 id 反查 oauser 用户名用于展示
' （嵌套守卫：VBScript 的 And 不短路，禁止 "IsNumeric(x) And CLng(x)" 写法）
If IsNumeric(docReporter) Then
    If CLng(docReporter) > 0 Then
        Set rs1 = Q("SELECT username FROM oauser WHERE id=" & docReporter)
        If Not rs1.EOF Then docReporterName = rs1("username") & ""
        rs1.Close
        Set rs1 = Nothing
    End If
End If
If docReporterName = "" Then docReporterName = "未知记者"

' 主记者（上稿记者）uid：doc.Reporter 数值化；0 表示缺失/悬空（UI 不渲染主记行）
mainUid = 0
If IsNumeric(docReporter) Then
    If CLng(docReporter) > 0 Then mainUid = CLng(docReporter)
End If

' 提交时间：FmtDateTime 已产出 "yyyy/mm/dd HH:mm" 最终展示形态（供打印头与
' 隐藏域），无需再截断——【引擎规避 2.3.22】不要对 "yyyy/mm/dd HH:mm" 再做
' IsDate 判断：美式区域解析 yyyy/mm/dd 会失败，曾致提交时间被清空

' 播出时间规范化为 yyyy-mm-dd：该列统一为 datetime 存储（历史行时间部分恒为
' 0 点），date 输入框不接受含时间的值，须剥离时间部分后再回填。
' FmtDate 产出 ISO "yyyy-mm-dd"，IsDate 对 ISO 格式恒可解析，Left(,10) 幂等
If IsDate(docGjdata) Then
    docGjdata = Left(docGjdata, 10)
Else
    docGjdata = ""
End If

' 审稿人显示名解析：doc.modder 存审稿人用户ID（关联 oauser.id）。
' 注意：VBScript 的 And 不做短路求值，两侧都会执行——若写成
' "IsNumeric(x) And CLng(x) > 0"，x 为空串时 CLng("") 即抛 Type Mismatch，
' 故必须用嵌套 If 分层守卫（docModder 新建时为空串）
If IsNumeric(docModder) Then
    If CLng(docModder) > 0 Then
        Set rs1 = Q("SELECT username FROM oauser WHERE id=" & docModder)
        If Not rs1.EOF Then docModderName = rs1("username") & ""
        rs1.Close
        Set rs1 = Nothing
    End If
End If

' 审稿日期规范化为 yyyy-mm-dd（格式同播出时间），空值保持为空
If IsDate(docModtime) Then
    docModtime = Left(docModtime, 10)
Else
    docModtime = ""
End If

' 状态文本
If docStatus = 1 Then
    docStatusText = "已通过"
ElseIf docStatus = 2 Then
    docStatusText = "未通过"
Else
    docStatusText = "未审"
    docStatus = 0
End If

' 播出时间规范化为 yyyy-mm-dd（<input type="date"> 的合法取值格式）：
' 数据库返回 DATETIME（含时间部分）时截取日期段；为空/非法时回退为当天。
' 否则提交空串或带时间的值会触发 MySQL "Incorrect date value"
If IsDate(docGjdata) Then
    docGjdata = Left(docGjdata, 10)
Else
    docGjdata = Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)
End If

' 绑定记者与各自得分（doc_reporters，一稿可多记，分别打分；score 十分制 0~10 可一位小数）
Set repList = Crt("Scripting.Dictionary")   ' user_id -> Array(用户名, 得分文本)
If ScoreReady() Then
    If id <> 0 Then
        Set rsScore = Q("SELECT dr.user_id, u.username AS rname, dr.score" & _
                                   " FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id" & _
                                   " WHERE dr.doc_id = " & id & " ORDER BY dr.user_id")
        Do While Not rsScore.EOF
            repList(CLng(rsScore("user_id"))) = Array(rsScore("rname") & "", rsScore("score") & "")
            rsScore.MoveNext
        Loop
        rsScore.Close
        Set rsScore = Nothing
    End If
End If

' 归属校验（读端）：记者（jz）可编辑「绑定表任一记录」或「主记者=本人」的稿件。
' 置于 ScoreReady 门外：计分表缺失导致绑定为空时仍按主记者放行，绝不越权放行
If id <> 0 And Session("jb") <> "bj" And Session("jb") <> "admin" Then
    ownUid = Session("user_id") & ""
    If Not IsNumeric(ownUid) Then ownUid = "0"
    ownOk = False
    If CLng(ownUid) > 0 Then
        ownOk = repList.Exists(CLng(ownUid))
        If Not ownOk Then
            If mainUid = CLng(ownUid) Then ownOk = True
        End If
    End If
    If Not ownOk Then
        If g3Ready Then
            g3.Close
            Set g3 = Nothing
        End If
        conn.Close
        Set conn = Nothing
        ' 越权读稿：回稿件库并经 denied 标记触发自动消隐弹框提示（gjgl.asp）
        Response.Redirect "gjgl.asp?denied=edit"
        Response.End
    End If
End If
isEditorUi = (Session("jb") = "bj" Or Session("jb") = "admin")

' —— 协作层（feature/collab-edit）：编辑锁感知 + 修改记录装载 ——
revListHtml = ""
lockHtml = ""
collabOn = False
If CollabReady() Then
    collabOn = True
    If id <> 0 Then
        ' 其他活跃编辑者（90 秒内有心跳；本人除外）
        Dim myUidE
        myUidE = Session("user_id") & ""
        If Not IsNumeric(myUidE) Then myUidE = "0"
        Dim rsLkE, lkName, lkSecs
        Set rsLkE = Q("SELECT user_name, TIMESTAMPDIFF(SECOND, hb_time, NOW()) AS secs" & _
                                 " FROM doc_edit_locks WHERE doc_id=" & id & _
                                 " AND user_id <> " & CLng(myUidE) & _
                                 " AND hb_time >= DATE_SUB(NOW(), INTERVAL 90 SECOND)")
        Do While Not rsLkE.EOF
            lkName = rsLkE("user_name") & ""
            lkSecs = CLng(rsLkE("secs") & "")
            lockHtml = lockHtml & "<p class=""is-size-7 mb-0""><span class=""tag is-warning is-light mr-1""><i data-lucide=""pen-line""></i>" & Server.HTMLEncode(lkName) & " 正在编辑</span><span class=""has-text-grey"">" & (lkSecs \ 60 + 1) & " 分钟前开始操作</span></p>"
            rsLkE.MoveNext
        Loop
        rsLkE.Close
        Set rsLkE = Nothing

        ' 修改记录（最近 8 条：编辑者 + 身份 + 时间 + 痕迹摘要）；仅统计含真实文本增删的记录。
        ' 【引擎规避 2.3.22】DATETIME 列经 FmtDate 系助手格式化；身份双路解析：
        '   ① editor_id 联 oauser（主键唯一，不翻倍）；
        '   ② id 联不上（账号被删等悬空场景）→ 按 editor_name 关联子查询兜底
        '      （LIMIT 1 防同名多行导致结果翻倍）；
        '   ③ 两者皆失 → '记者'。历史悬空行由此恢复身份展示与「仅看编辑」过滤。
        ' （徽章只标身份不标动作——部分编辑也以本人身份提交稿件）
        Dim rsRev, revTimeV, revNameV, revDiffV, revCount, revRoleV, revClsV, revTagV
        revCount = 0
        Set rsRev = Q("SELECT r.editor_name, DATE_FORMAT(r.edit_time, '%Y-%m-%d %H:%i:%s') AS edit_time, r.diff_html, COALESCE(uid_u.urole, (SELECT u2.urole FROM oauser u2 WHERE u2.username = r.editor_name ORDER BY u2.id LIMIT 1), '记者') AS urole FROM doc_revisions r LEFT JOIN oauser uid_u ON uid_u.id = r.editor_id WHERE r.doc_id=" & id & " ORDER BY r.id DESC LIMIT 8")
        Do While Not rsRev.EOF
            revNameV = rsRev("editor_name") & ""
            revTimeV = FmtDateTime(rsRev("edit_time"))
            revRoleV = rsRev("urole") & ""
            revClsV = "rev-rep"
            revTagV = "<span class=""tag is-small"">记者</span>"
            ' 编辑侧身份判定与 loginsave 的 jb 映射同口径：用户类别非「记者」
            ' 者（编辑/管理员/总监/副总/制片人/责任编辑）登录后均为编辑侧，
            ' 徽章统一标「编辑」；悬空 editor_id（IFNULL 兜底）按记者展示
            If InStr("|编辑|管理员|总监|副总|制片人|责任编辑|", "|" & revRoleV & "|") > 0 Then
                revClsV = "rev-editor"
                revTagV = "<span class=""tag is-small is-link"">编辑</span>"
            End If
            revDiffV = RenderRevDiff(rsRev("diff_html") & "")
            If revDiffV <> "" Then
                revCount = revCount + 1
                revListHtml = revListHtml & "<div class=""rev-item " & revClsV & """><p class=""rev-meta""><b>" & Server.HTMLEncode(revNameV) & "</b> " & revTagV & " 修改于 " & Server.HTMLEncode(revTimeV) & "</p><div class=""rev-diff"">" & revDiffV & "</div></div>"
            End If
            rsRev.MoveNext
        Loop
        rsRev.Close
        Set rsRev = Nothing
    End If
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "编辑稿件" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.4.1/dist/css/style.css" onerror="this.onerror=null;this.href='vendor/wangeditor/style.css';">
<link rel="stylesheet" href="css/revdiff.css?v=20260922">
</head>
<body class="has-navbar-fixed-top" data-doc-id="<%=id%>" data-collab="<%If collabOn Then%>1<%Else%>0<%End If%>" data-keepalive="off">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <% ' WP 经典式双栏布局：左栏标题+编辑器（三分之二），右栏四个面板（≤768px 自动堆叠） %>
    <div class="page-head">
      <button type="button" class="button is-small is-light" onclick="returnToList();" aria-label="返回稿件库" title="返回稿件库">
        <span class="icon is-small"><i data-lucide="arrow-left"></i></span>
      </button>
      <h1 class="title is-4">编辑稿件</h1>
    </div>
<% ' 编辑软锁提示：他人正打开本稿编辑（心跳 90 秒内） %>
<%If collabOn And lockHtml <> "" Then%>
    <div class="notification is-warning is-light py-2" id="editLockBanner">
      <span class="is-size-7 has-text-weight-bold mr-1">注意：</span>
      <%=lockHtml%>
    </div>
<%End If%>
    <form name="myform" action="savedoc.asp?id=<%=id%>" method="post" onsubmit="doSubmit(event);">
      <% ' 乐观锁基线 + 修改痕迹（由 revdiff.js 在提交前生成） %>
      <input type="hidden" name="baseVer" id="baseVer" value="<%If collabOn Then%><%=baseVer%><%Else%>0<%End If%>">
      <input type="hidden" name="RevDiff" id="RevDiff" value="">
      <% ' 列间距：Bulma 1.0 已删除 .is-variable，间距修饰直接写在容器上（is-4 = 1rem，与旧写法等值） %>
      <div class="columns is-4">
        <% ' 左栏：标题 + 编辑器（移动端整栏堆叠；桌面 flex 撑满与右栏底对齐） %>
        <div class="column is-three-quarters doc-left-col">
          <div class="field mb-2">
            <% ' 修改记录按钮与标题输入框同行右置（编辑视觉焦点在标题+正文，
               '  右栏属性面板无暇顾及）；版本号收入弹窗标题，按钮只留条数 %>
            <div class="control doc-title-row">
              <input class="input" type="text" id="DocTitle" name="DocTitle" maxlength="100" placeholder="在此输入稿件标题" value="<%=Server.HTMLEncode(docTitle)%>">
<%If collabOn And id <> 0 And revCount > 0 Then%>
              <button type="button" class="button is-light rev-head-btn" onclick="toggleRevPanel();" title="查看本稿的历次修改（当前版本 v<%=baseVer%>，含编辑审稿与记者修改）">
                <span class="icon is-small"><i data-lucide="history"></i></span>
                <span>修改记录 <strong class="has-text-link"><%=revCount%></strong> 条</span>
              </button>
<%End If%>
            </div>
          </div>
          <div class="editor-area">
            <div id="toolbar-container"></div>
            <div id="editor-container"></div>
            <% ' 字数统计条：随编辑实时刷新（口径与刷新时机见 DocEdit.js 的 updateWordCount），
               '  供编辑预估稿件长度；位于 .editor-area 内，全屏编辑时同样可见 %>
            <div class="word-count-bar" id="wordCountBar">
              <span class="icon is-small"><i data-lucide="sigma"></i></span>
              <span>字数 <strong id="wordCountNum">0</strong></span>
            </div>
            <!-- 编辑前的既有正文（经 HTMLEncode 安全嵌入），供编辑器初始化 -->
            <textarea id="InitialContent" style="display:none;"><%=Server.HTMLEncode(docContent)%></textarea>
            <!-- 编辑器 HTML 正文，提交前由编辑器同步至此隐藏域 -->
            <textarea name="EditorContent" id="EditorContent" style="display:none;"></textarea>
          </div>
        </div>
        <% ' 右栏：桌面为侧栏面板；≤768px 转为贴边按钮呼出的抽屉浮层 %>
        <div class="column is-one-quarter doc-side-col" id="docSideCol">
          <div class="box doc-publish-panel mb-3">
            <h2 class="title is-6 mb-2">发布</h2>
            <button class="button is-primary is-fullwidth mb-2" type="submit">
              <span class="icon is-small"><i data-lucide="save"></i></span><span>保存到服务器</span>
            </button>
            <button class="button is-fullwidth" type="button" onclick="printDoc();">
              <span class="icon is-small"><i data-lucide="printer"></i></span><span>打印稿件</span>
            </button>
            <% ' 单篇下载：前端以当前编辑器内容（含格式与旧稿遗留样式）生成 Word 兼容 doc，
               ' 不含打印标头；新建未保存的草稿同样可下载（downDoc 在 DocEdit.js） %>
            <button class="button is-fullwidth mt-2" type="button" onclick="downDoc();">
              <span class="icon is-small"><i data-lucide="file-down"></i></span><span>下载稿件（doc）</span>
            </button>
          </div>
          <div class="box mb-3">
            <h2 class="title is-6 mb-2">作者信息</h2>
            <div style="position:relative;">
              <div id="repRows" class="mb-1"></div>
<%If isEditorUi Then%>
              <div id="mainPick" style="display:none;position:absolute;top:0;left:0;z-index:60;background:#fff;border:1px solid hsl(0,0%,86%);border-radius:4px;box-shadow:0 2px 8px rgba(0,0,0,.12);padding:.5rem;width:240px;">
                <input class="input is-small" type="text" id="mainPickSearch" placeholder="输入姓名筛选记者" autocomplete="off">
                <div id="mainPickList" style="max-height:220px;overflow:auto;margin-top:.35rem;"></div>
              </div>
<%End If%>
            </div>
            <details class="mt-1">
              <summary class="is-size-7 has-text-link" style="cursor:pointer;">添加 / 调整合作记者（可多选）</summary>
              <input class="input is-small mt-1" type="text" id="repSearch" placeholder="输入用户名过滤" autocomplete="off" style="max-width:220px;">
              <div id="repListBox" class="mt-1" style="max-height:200px;overflow:auto;border:1px solid hsl(0,0%,90%);border-radius:4px;padding:.25rem .5rem;">
<%
' 全量用户循环：输出合作记者复选框（排除主记者——上稿记者固定绑定、不可解绑）；
' 同时输出 JS 数据（repUsers 全量名单 / repInit 绑定 / repScores 得分）供行渲染
repJs = ""
initJs = ""
scoreJs = ""
Set rsRepAll = Q("SELECT id, username, urole FROM oauser ORDER BY id ASC")
Do While Not rsRepAll.EOF
    uidTmp = CLng(rsRepAll("id"))
    If repJs <> "" Then repJs = repJs & ","
    ' 键带引号：repData 以 JSON 岛输出，JSON.parse 要求字符串键
    repJs = repJs & """" & uidTmp & """:" & JsStr(rsRepAll("username") & "")
    If repList.Exists(uidTmp) Then
        If initJs <> "" Then initJs = initJs & ","
        initJs = initJs & uidTmp
        If scoreJs <> "" Then scoreJs = scoreJs & ","
        scoreJs = scoreJs & """" & uidTmp & """:" & JsStr(repList(uidTmp)(1))
    End If
    If uidTmp <> mainUid Then
%>
                <label class="rep-row" data-name="<%=Server.HTMLEncode(rsRepAll("username") & "")%>" style="display:flex;align-items:center;padding:2px 0;">
                  <input type="checkbox" class="rep-cb mr-1" name="rep_<%=uidTmp%>" value="1"<%If repList.Exists(uidTmp) Then%> checked<%End If%>>
                  <span><%=Server.HTMLEncode(rsRepAll("username") & "")%><span class="has-text-grey is-size-7">（<%=Server.HTMLEncode(rsRepAll("urole") & "")%>）</span></span>
                </label>
<%
    End If
    rsRepAll.MoveNext
Loop
rsRepAll.Close
Set rsRepAll = Nothing
%>
              </div>
            </details>
          </div>
<script type="application/json" id="repData"><%If repJs <> "" Then%>{"users":{<%=repJs%>},"init":[<%=initJs%>],"scores":{<%=scoreJs%>},"main":<%=mainUid%>,"mainName":<%=JsStr(docReporterName)%>,"isEditor":<%=LCase(CStr(isEditorUi))%>}<%End If%></script><input type="hidden" name="repListCur" value="<%=initJs%>">
<input type="hidden" name="mainReporter" id="mainReporterHid" value="<%=mainUid%>">
          <div class="box mb-3 doc-attr-panel">
            <h2 class="title is-6 mb-2">稿件属性</h2>
            <div class="ufield">
              <div class="ufield-label"><label class="label is-small mb-0" for="gjdata">播出时间</label></div>
              <div class="ufield-body"><input class="input is-small" type="date" id="gjdata" name="gjdata" value="<%=Server.HTMLEncode(docGjdata)%>"></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label is-small mb-0" for="status">审稿状态</label></div>
              <div class="ufield-body">
<%If isEditorUi Then%>
                <% ' 编辑端：下拉框即状态控件且选中项就是当前状态，通栏占满不并排挤压；
                   '  彩色状态标签仅保留给只读的记者端 %>
                <div class="select is-small is-fullwidth"><select id="status" name="status">
                  <option value="0"<%If docStatus = 0 Then%> selected<%End If%>>未审</option>
                  <option value="1"<%If docStatus = 1 Then%> selected<%End If%>>通过</option>
                  <option value="2"<%If docStatus = 2 Then%> selected<%End If%>>不通过</option>
                </select></div>
<%Else%>
                <span class="tag <%If docStatus = 1 Then%>is-success<%ElseIf docStatus = 2 Then%>is-danger<%Else%>is-warning is-light<%End If%>"><%=docStatusText%></span>
<%End If%>
<%If docModderName <> "" Then%>
                <% ' 审稿人信息置于控件列内部独立一行——放 .ufield 层会被 flex 横排
                   '  到下拉框右侧，将其挤压至无法阅读 %>
                <p class="help mb-0"><span class="is-size-7 has-text-grey">审稿人：</span><span class="is-size-7"><%=Server.HTMLEncode(docModderName)%><%If docModtime <> "" Then%>（<%=Server.HTMLEncode(docModtime)%>）<%End If%></span></p>
<%End If%>
              </div>
            </div>
          </div>
          <% ' mb-3 不加：末面板与编辑器底对齐（CSS 间距助手带 !important 不可覆盖） %>
<%
' —— 平台标签显示名（site_settings 可改名；读取失败回退 标准/新媒；不做缓存取最新值）——
Dim plat0, plat1, rsPlat
plat0 = "标准"
plat1 = "新媒"
On Error Resume Next
Err.Clear
Set rsPlat = Nothing
If g3Ready Then Set rsPlat = g3.Query("SELECT setting_key, setting_value FROM site_settings" & _
    " WHERE setting_key IN ('tag_platform_0_name','tag_platform_1_name')")
If IsEmpty(rsPlat) Then
    If adodbMode <> "off" Then Set rsPlat = conn.Execute("SELECT setting_key, setting_value FROM site_settings" & _
        " WHERE setting_key IN ('tag_platform_0_name','tag_platform_1_name')")
End If
If Err.Number = 0 And Not IsEmpty(rsPlat) Then
    Do While Not rsPlat.EOF
        If (rsPlat("setting_key") & "") = "tag_platform_0_name" And Trim(rsPlat("setting_value") & "") <> "" Then plat0 = Left(Trim(rsPlat("setting_value") & ""), 20)
        If (rsPlat("setting_key") & "") = "tag_platform_1_name" And Trim(rsPlat("setting_value") & "") <> "" Then plat1 = Left(Trim(rsPlat("setting_value") & ""), 20)
        rsPlat.MoveNext
    Loop
    rsPlat.Close
    Set rsPlat = Nothing
End If
Err.Clear
On Error GoTo 0
' —— 全站标签数据与当前稿件已选标签输出为 JS 数组，由前端渲染搜索+点选控件 ——
' （隐藏域 tagid 由脚本维护，保存时随表单提交，后端同步逻辑不变）
' kind：1 平台 / 2 类型 / 3 专栏——前端据此把「类型」渲染为单选、其余多选；
' 分类列未就绪时全部按专栏（3）输出（行为与旧版一致）
tagJs = ""
tagSelJs = ""
Dim tagKindOn, tagKindNum
tagKindOn = TagKindReady()
If tagKindOn Then
    Set rsAllTags = Q("SELECT id, name, color, kind+0 AS kindNum FROM tags ORDER BY id ASC")
Else
    Set rsAllTags = Q("SELECT id, name, color FROM tags ORDER BY id ASC")
End If
Do While Not rsAllTags.EOF
    hasTags = True
    If tagKindOn Then
        tagKindNum = DpValLng(rsAllTags("kindNum") & "")
    Else
        tagKindNum = 3
    End If
    If tagJs <> "" Then tagJs = tagJs & ","
    ' 严格 JSON 格式（键带引号），供前端 JSON.parse 解析
    tagJs = tagJs & "{""id"":" & CLng(rsAllTags("id")) & ",""name"":" & JsStr(rsAllTags("name") & "") & ",""color"":" & JsStr(TagColor(rsAllTags("color"))) & ",""kind"":" & tagKindNum & "}"
    If docTagMap.Exists(CLng(rsAllTags("id"))) Then
        If tagSelJs <> "" Then tagSelJs = tagSelJs & ","
        tagSelJs = tagSelJs & CStr(CLng(rsAllTags("id")))
    End If
    rsAllTags.MoveNext
Loop
rsAllTags.Close
Set rsAllTags = Nothing
' 标签数据输出完毕，此后仅渲染静态表单：释放连接
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
%>
          <div class="box">
            <h2 class="title is-6 mb-2">标签</h2>
            <% ' 平台标签（即稿件类型，单选）与类型/专栏同面板、同标签形态；显示名可在标签管理改名 %>
            <div class="field">
              <div class="control is-flex" style="gap:.35rem;flex-wrap:wrap;">
                <label class="tag is-medium plat-opt<%If docType = 0 Then%> is-selected<%End If%>"><input type="radio" name="doctype" value="0"<%If docType = 0 Then%> checked<%End If%>><%=Server.HTMLEncode(plat0)%></label>
                <label class="tag is-medium plat-opt<%If docType = 1 Then%> is-selected<%End If%>"><input type="radio" name="doctype" value="1"<%If docType = 1 Then%> checked<%End If%>><%=Server.HTMLEncode(plat1)%></label>
              </div>
            </div>
            <div class="control">
            <span id="tagSelBox" class="tag-sel"></span>
            <input type="text" id="tagSearch" class="input is-small" style="width:220px;display:inline-block;" placeholder="输入关键字筛选标签，点选加入" autocomplete="off">
            <input type="button" id="tagToggle" class="button is-small" value="展开全部" style="display:none;" onclick="toggleTagList();">
            <span id="tagList"></span>
            <% ' 无标签提示为块级独立行，避免与输入控件同行挤压 %>
            <%If Not hasTags Then%>
            <p class="help mt-1 mb-0">暂无可选标签，可由编辑在「标签管理」中创建。</p>
            <%End If%>
            <% ' 标签数据/已选集合（前端标签选择器的数据源；隐藏域 tagid 随选中态由 JS 同步） %>
            <input type="hidden" id="tagData" value="<%=Server.HTMLEncode(tagJs)%>">
            <input type="hidden" id="tagSelData" value="<%=tagSelJs%>">
            </div>
            <input type="hidden" id="docTypeVal" value="<%=docType%>">
            <input type="hidden" id="ReporterName" value="<%=Server.HTMLEncode(docReporterName)%>">
            <input type="hidden" id="docSubmitTime" value="<%=Server.HTMLEncode(docSubmit)%>">
            <input type="hidden" id="modderNameVal" value="<%=Server.HTMLEncode(docModderName)%>">
            <input type="hidden" id="modTimeVal" value="<%=Server.HTMLEncode(docModtime)%>">
          </div>
        </div>
      </div>

      <% ' 移动端面板抽屉：贴边圆形按钮呼出/收起右栏（桌面隐藏，CSS §23 控制） %>
      <button type="button" id="panelToggle" class="button is-link panel-fab" aria-label="稿件面板" title="稿件面板">
        <span class="icon"><i data-lucide="sliders-horizontal"></i></span>
      </button>
      <div id="panelBackdrop" class="panel-backdrop"></div>

<% ' 修改记录浮窗：由标题区「修改记录」按钮唤起（仅含真实文本增删的版本），紧凑弹层不占版面 %>
<%If collabOn And id <> 0 And revCount > 0 Then%>
    <div class="modal" id="revModal">
      <div class="modal-background" onclick="toggleRevPanel();"></div>
      <div class="modal-card ui-modal-sm ui-modal-rev">
        <header class="modal-card-head">
          <p class="modal-card-title">修改记录（<%=revCount%>）<span class="tag is-link is-light ml-2" style="vertical-align:middle;" title="当前版本号">v<%=baseVer%></span></p>
          <button type="button" class="delete" aria-label="关闭" onclick="toggleRevPanel();"></button>
        </header>
        <% ' 身份过滤：勾选后视图仅保留 .rev-editor（编辑）条目，客户端过滤
           ' 与翻页器联动；全部被滤掉时显示空态（JS 控制 revEmpty 显隐） %>
        <div class="rev-filter">
          <label class="checkbox is-size-7">
            <input type="checkbox" id="revOnlyEditor">
            仅看编辑
          </label>
        </div>
        <% ' 翻页条：整篇修订的 diff 往往很长，平铺+内滚翻找低效——改为逐条翻看。
           ' 仅 1 条时由 JS 保持 hidden；←/→ 方向键同样可翻页 %>
        <div class="rev-pager" id="revPager" hidden>
          <button type="button" class="button is-small is-light" id="revPrev" aria-label="上一条" title="上一条（← 方向键）">
            <span class="icon"><i data-lucide="chevron-left"></i></span>
          </button>
          <span class="rev-pager-pos" id="revPos"></span>
          <button type="button" class="button is-small is-light" id="revNext" aria-label="下一条" title="下一条（→ 方向键）">
            <span class="icon"><i data-lucide="chevron-right"></i></span>
          </button>
        </div>
        <section class="modal-card-body">
          <div class="rev-list">
            <%=revListHtml%>
            <p class="rev-empty" id="revEmpty" hidden>暂无编辑记录</p>
          </div>
        </section>
      </div>
    </div>
<%End If%>
    </form>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
<script src="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.4.1/dist/index.js"></script>
<script>
// CDN 不可用（离线/被墙）时回退到本地副本；initEditor 的重试机制会等 wangEditor 就绪
window.wangEditor || document.write('<script src="vendor/wangeditor/index.js"><\/script>');
</script>
<script src="vendor/dmp/diff_match_patch.js"></script>
<script src="js/revdiff.js?v=20261019"></script>
<script src="js/DocEdit.js?v=20261101"></script>
</body>
</html>
 