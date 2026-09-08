<%@ Language=VBScript CodePage=65001 %>
<!--#include file="./conn.asp"-->
<%
' 一次性维护脚本：按旧标题标签回填稿件类型（doc.type）
' 规则：DocTitle 含【新媒用稿】→ type=1（新媒稿件）；否则 type=0（全平台/电视）。
' 幂等：可重复执行，结果只由标题决定。执行前默认先预览，?go=1 才实际更新。
' 用法：管理员访问 fix_doctype.asp 预览 → fix_doctype.asp?go=1 执行。
' 注：CodePage=65001 使中文字面量按 UTF-8 解析，保证 LIKE 匹配不受文件编码影响。
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp"
    Response.End
End If

Dim goRun, rs
Dim cntTotal, cntTag, cntType1, cntType0

goRun = (Request.QueryString("go") = "1")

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

' 执行更新：单条 SQL 按标题条件全量回填（IF 为 MySQL 函数）
If goRun Then
    conn.Execute "UPDATE doc SET type=IF(DocTitle LIKE '%【新媒用稿】%',1,0)"
End If

' 统计：总数 / 含标签数 / 当前 type 分布
' 改用三条 COUNT(*) 查询（gjgl.asp 已验证该驱动下返回可靠数值），
' 规避 SUM(布尔表达式) 返回 DECIMAL 时 MyODBC 的布尔/字节数组映射问题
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

' 预览清单：含标签稿件抽样（前 30 条），执行模式下也列出用于核对结果
Dim tagList, tagHtml
tagHtml = ""
Set rs = conn.Execute("SELECT id, DocTitle, type+0 AS typeNum FROM doc " & _
    "WHERE DocTitle LIKE '%【新媒用稿】%' ORDER BY id DESC LIMIT 30")
' 取值统一先 & "" 转字符串、再经 ValLng 转整数：Field 不作过程实参，
' 且历史行 type 为 NULL 时（& "" 得空串）CLng("") 会抛 Type Mismatch
Dim rowId, rowTitle, rowIsNew, rowTypeText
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

conn.Close
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>稿件类型回填（旧标签【新媒用稿】）</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <h1 class="title is-4">稿件类型回填（旧标签【新媒用稿】）</h1>

    <%If goRun Then%>
    <div class="notification is-success is-light py-2">已执行更新：DocTitle 含【新媒用稿】→ type=1，否则 type=0。可重复执行（幂等）。</div>
    <%Else%>
    <div class="notification is-info is-light py-2">预览模式：尚未修改数据。确认下方统计与抽样无误后，点击执行按钮实际更新。</div>
    <%End If%>

    <div class="box">
      <table class="table is-fullwidth is-narrow">
        <tbody>
          <tr><th>稿件总数</th><td><%=cntTotal%></td></tr>
          <tr><th>标题含【新媒用稿】</th><td><%=cntTag%></td></tr>
          <tr><th>当前 type=1（新媒）</th><td><%=cntType1%></td></tr>
          <tr><th>当前 type=0（电视）</th><td><%=cntType0%></td></tr>
        </tbody>
      </table>
<%If Not goRun Then%>
      <a class="button is-primary is-link" href="fix_doctype.asp?go=1" onclick="return confirm('确认按标题标签回填全部稿件 type 字段？')">执行回填</a>
<%End If%>
    </div>

    <h2 class="title is-5">含标签稿件抽样（最新 30 条）</h2>
    <div class="table-container">
    <table class="table is-fullwidth is-striped is-narrow">
      <thead><tr><th>ID</th><th>标题</th><th>type=1</th></tr></thead>
      <tbody><%=tagHtml%></tbody>
    </table>
    </div>

    <div class="buttons mt-4">
      <a class="button is-light" href="gjgl.asp">返回稿件库</a>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 那坡县融媒体中心</div></footer>
</body>
</html>
