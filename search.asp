<% @language="vbscript" %>
<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<%
' 稿件搜索页
' 说明：原页面依赖 SelectDate.asp 的 IE 日历控件，现改用 HTML5 原生 <input type="date">；
' 原通过 session("Sql") 传递整条 SQL 翻页，现仅保存 WHERE 条件，配合 MySQL LIMIT 分页
If Session("jb") = "" Then
    Response.Write "您没有登陆系统，请登陆后使用！"
    Response.End
End If

Dim strSql, rs, rsCount, iLoop
Dim iPageNum, iRowsPerPage, totalRecords, totalPages, strWhere
Dim kw, jzmc, gjdata, docdata, docdataks, docdatajs, tagid
Dim rowId, docTitle, docSubmit, docPlay, docReporter
Dim docTags, rsT, docType

' 转义单引号，防止用户输入破坏 SQL 结构（MySQL/SQLite 通用写法）
Function SqlStr(s)
    SqlStr = Replace(Trim(s & ""), "'", "''")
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
'   表单提交（ssxs=shi 且非翻页回传）→ 依据表单值生成条件并保存到 Session
'   翻页回传（sffy=shi）→ 复用 Session 中的条件
'   直接访问 → 空条件（WHERE 1=2，沿用原有"未搜索不显示结果"的行为）
If Request("ssxs") = "shi" And Request("sffy") <> "shi" Then
    strWhere = " WHERE 1=1"
    kw = SqlStr(Request.Form("keyword"))
    If kw <> "" Then strWhere = strWhere & " AND DocTitle LIKE '%" & kw & "%'"
    jzmc = SqlStr(Request.Form("jzmc"))
    If jzmc <> "" Then strWhere = strWhere & " AND Reporter IN (SELECT id FROM oauser WHERE 用户名='" & jzmc & "')"
    ' 标签筛选：选中的标签须挂在该稿件上（doc_tags 关联子查询；
    ' doc_tags 无 id 列，外层 id 无歧义）
    tagid = Trim(Request.Form("tagid") & "")
    If tagid <> "" And IsNumeric(tagid) Then strWhere = strWhere & " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & CLng(tagid) & ")"
    ' 稿件类型筛选：0=全平台（电视） 1=新媒
    tagid = Trim(Request.Form("docType") & "")
    If tagid = "0" Or tagid = "1" Then strWhere = strWhere & " AND d.type=" & tagid
    gjdata = SqlStr(Request.Form("gjdata"))
    If gjdata <> "" Then strWhere = strWhere & " AND gjdata='" & gjdata & "'"
    docdata = SqlStr(Request.Form("docdata"))
    If docdata <> "" Then strWhere = strWhere & " AND Docdata LIKE '%" & docdata & "%'"
    docdataks = SqlStr(Request.Form("docdataks"))
    docdatajs = SqlStr(Request.Form("docdatajs"))
    If docdataks <> "" And docdatajs <> "" Then
        strWhere = strWhere & " AND Docdata >= '" & docdataks & "' AND Docdata <= '" & docdatajs & "'"
    End If
    Session("SearchWhere") = strWhere
ElseIf Request("sffy") = "shi" Then
    strWhere = Session("SearchWhere") & ""
Else
    strWhere = " WHERE 1=2"
    Session("SearchWhere") = strWhere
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

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示
strSql = "SELECT d.*, u.用户名 AS reporterName, d.type+0 AS typeNum FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere & " ORDER BY d.id DESC LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open strSql, conn, 1, 1
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>稿件搜索</title>
<style>
body {
  margin: 0;
  font-family: "Microsoft YaHei", SimSun, sans-serif;
  font-size: 10.5pt;
  color: #000;
}
main { padding: 12px 16px; }
.search-form {
  margin-bottom: 16px;
  padding: 10px 14px;
  border: 1px solid #3366CC;
}
.search-form fieldset {
  border: 0;
  margin: 0;
  padding: 0;
}
.search-form .row {
  margin: 6px 0;
}
.search-form label {
  display: inline-block;
  width: 90px;
  text-align: right;
  margin-right: 6px;
}
.search-form input[type="text"],
.search-form input[type="date"],
.search-form select {
  padding: 2px 4px;
  border: 1px solid #A0A0A0;
  font-size: 10.5pt;
}
.search-form button {
  padding: 3px 16px;
}
.search-form .hint { color: #888; font-size: 9pt; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 9pt;
  line-height: 150%;
}
th, td {
  border: 1px solid #E5ECF9;
  padding: 4px 6px;
  text-align: center;
  vertical-align: middle;
}
th { background-color: #E5ECF9; }
tbody tr:nth-child(even) { background-color: #F0F0F0; }
a { color: #3366CC; text-decoration: none; }
a:hover { color: #FF0080; text-decoration: underline; }
.pending { color: #0000FF; }
.del { color: #C00; }
.tag {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid rgba(0, 0, 0, .25);
  border-radius: 3px;
  font-size: 8pt;
  margin: 1px;
}
.pager {
  margin-top: 10px;
  text-align: right;
  font-size: 9pt;
}
.pager a {
  margin: 0 3px;
  text-decoration: none;
}
.pager a:hover {
  color: #FF0080;
  text-decoration: underline;
}
.pager strong { color: #008000; }
.pager .dim { color: #999; }
.pager .pgnum {
  width: 3em;
  text-align: center;
  border: 1px solid #A0A0A0;
  padding: 1px 2px;
}
.pager button { padding: 1px 8px; }
.page-foot {
  padding: 10px;
  text-align: center;
  font-size: 9pt;
}
</style>
<script>
function goPage(base) {
  var input = document.getElementById('pgnum');
  var v = parseInt(input.value, 10);
  var max = parseInt(input.getAttribute('data-max'), 10);
  if (isNaN(v) || v < 1) { v = 1; }
  if (isNaN(max) || max < 1) { max = 1; }
  if (v > max) { v = max; }
  location.href = base + v;
}
</script>
</head>
<body>
<!--#include file="nav.asp"-->
<main>
<form class="search-form" action="search.asp?ssxs=shi" method="post" onsubmit="return jcDoc();">
  <fieldset>
    <legend>稿件查询条件</legend>
    <div class="row">
      <label for="keyword">稿件标题：</label>
      <input type="text" id="keyword" name="keyword" size="24" placeholder="支持模糊查询">
      <span class="hint">（输入标题关键字即可）</span>
    </div>
    <div class="row">
      <label for="jzmc">记者名称：</label>
      <input type="text" id="jzmc" name="jzmc" size="20">
    </div>
    <div class="row">
      <label for="docType">稿件类型：</label>
      <select id="docType" name="docType">
        <option value="">全部</option>
        <option value="0">全平台（电视）</option>
        <option value="1">新媒</option>
      </select>
    </div>
    <div class="row">
      <label for="tagid">标　　签：</label>
      <select id="tagid" name="tagid">
        <option value="">全部</option>
<%
' 全站标签供下拉筛选
Set rsT = conn.Execute("SELECT id, name FROM tags ORDER BY id ASC")
Do While Not rsT.EOF
%>
        <option value="<%=CLng(rsT("id"))%>"><%=Server.HTMLEncode(rsT("name") & "")%></option>
<%
    rsT.MoveNext
Loop
rsT.Close
Set rsT = Nothing
%>
      </select>
    </div>
    <div class="row">
      <label for="gjdata">播出时间：</label>
      <input type="date" id="gjdata" name="gjdata">
    </div>
    <div class="row">
      <label for="docdata">提交时间：</label>
      <input type="date" id="docdata" name="docdata">
    </div>
    <div class="row">
      <label for="docdataks">提交时间段：</label>
      <input type="date" id="docdataks" name="docdataks">
      <span> -- </span>
      <input type="date" id="docdatajs" name="docdatajs">
    </div>
    <div class="row">
      <label></label>
      <button type="submit">提交查询</button>
    </div>
  </fieldset>
</form>

<table>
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
    docPlay     = rs("gjdata") & ""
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
  <td><%=CutText(docTitle, 20)%></td>
  <td><%If docType = 1 Then%><span class="tag" style="background:#FDEBD0;">新媒</span><%Else%><span class="tag" style="background:#E5ECF9;">全平台</span><%End If%></td>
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
  <td><%=CutText(docReporter, 20)%></td>
  <td><%=CutText(docPlay, 20)%></td>
  <td><%=CutText(docSubmit, 20)%></td>
  <td>
    <a href="DocEdit.asp?id=<%=rowId%>" target="_blank">编辑</a>
<%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
    | <a class="del" href="deldoc.asp?id=<%=rowId%>" onclick="return confirm('确定删除该稿件吗？');">删除</a>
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
<%
ShowNavBar()
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing
%>
</main>

<footer class="page-foot">2026 融媒体中心</footer>
<script>
function jcDoc() {
  var ks = document.getElementById('docdataks').value;
  var js = document.getElementById('docdatajs').value;
  if ((ks !== '' || js !== '') && (ks === '' || js === '')) {
    alert('提交时间段的起止日期必须同时填写');
    return false;
  }
  return true;
}
</script>
</body>
</html>
<%
' 分页导航（紧凑型：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    base = "search.asp?sffy=shi&iPageNum="
    Response.Write "<div class=""pager"">"
    If iPageNum > 1 Then
        Response.Write "<a href=""" & base & "1"" class=""pgbtn"">首页</a> <a href=""" & base & (iPageNum - 1) & """ class=""pgbtn"">上一页</a>"
    Else
        Response.Write "<span class=""dim"">首页 上一页</span>"
    End If
    Response.Write " | 第 <input type=""text"" id=""pgnum"" class=""pgnum"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}""> / <strong>" & totalPages & "</strong> 页 | "
    If iPageNum < totalPages Then
        Response.Write "<a href=""" & base & (iPageNum + 1) & """ class=""pgbtn"">下一页</a> <a href=""" & base & totalPages & """ class=""pgbtn"">末页</a>"
    Else
        Response.Write "<span class=""dim"">下一页 末页</span>"
    End If
    Response.Write " | <button type=""button"" onclick=""goPage('" & base & "')"">跳转</button> （合计 " & totalRecords & " 条）"
    Response.Write "</div>"
End Sub
%>
