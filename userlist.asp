<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<%
' 用户管理列表页（仅管理员）
' 权限模型：记者(jz)-编辑(bj)-管理员(admin) 三级
' 列表仅保留 ID、用户名、身份与操作（编辑/删除），部门、手机等信息已按需求移除
If Session("jb") <> "admin" Then
    Response.Redirect "index.asp"
    Response.End
End If

Dim strSql, rs, rsCount, pageNo, i, totalRecords, totalPages
Dim kw, strWhere, strKwUrl, pagerBase
Const PAGE_SIZE = 20

' SQL 字符串字面量安全化（\ 与 ' 均为 MySQL 转义字符，统一加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

' LIKE 通配符转义（\ % _ 前加 \，默认转义符即 \）
Function SqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    SqlLike = t
End Function

pageNo = Request.QueryString("page")
If pageNo = "" Or Not IsNumeric(pageNo) Then
    pageNo = 1
Else
    pageNo = CLng(pageNo)
End If
If pageNo < 1 Then pageNo = 1

' 用户名搜索（GET 提交，翻页链接保留关键字）
kw = Trim(Request.QueryString("kw") & "")
strWhere = ""
If kw <> "" Then strWhere = " WHERE 用户名 LIKE '%" & SqlLike(kw) & "%'"
strKwUrl = Server.URLEncode(kw)
pagerBase = "userlist.asp?kw=" & strKwUrl & "&page="

' MySQL 原生分页：COUNT(*) 取总数 + LIMIT 偏移,行数 定位当前页，
' 不再依赖 ADO 游标分页（PageSize/AbsolutePage 在 MySQL ODBC 下不可靠）
Set rsCount = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser" & strWhere)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + PAGE_SIZE - 1) \ PAGE_SIZE
If totalPages < 1 Then totalPages = 1
If pageNo > totalPages Then pageNo = totalPages

Set rs = Server.CreateObject("ADODB.Recordset")
strSql = "SELECT id, 用户名, 用户类别 FROM oauser" & strWhere & " ORDER BY id ASC LIMIT " & ((pageNo - 1) * PAGE_SIZE) & ", " & PAGE_SIZE
rs.Open strSql, conn, 1, 1
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>用户管理 - 用户列表</title>
<style>
body {
  margin: 0;
  font-family: "Microsoft YaHei", SimSun, sans-serif;
  font-size: 10.5pt;
  color: #000;
}
.page-head {
  padding: 8px 16px;
  background-color: #E5ECF9;
  font-weight: bold;
  font-size: 11pt;
}
.page-head a { color: #3366CC; text-decoration: none; }
main { padding: 12px 16px; }
.search-form {
  margin: 0 0 12px;
  padding: 8px 14px;
  border: 1px solid #3366CC;
}
.search-form input[type="text"] {
  padding: 2px 4px;
  border: 1px solid #A0A0A0;
  font-size: 10.5pt;
}
.search-form button { padding: 2px 16px; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 9pt;
  line-height: 150%;
}
th, td {
  border: 1px solid #DADADA;
  padding: 4px 8px;
  text-align: center;
  vertical-align: middle;
}
th { background-color: #EBEBEB; }
tbody tr:nth-child(even) { background-color: #F7F7F7; }
a { color: #3366FF; text-decoration: none; }
a:hover { color: #FF0080; text-decoration: underline; }
.del { color: #C00; }
.pager {
  margin-top: 12px;
  text-align: right;
  font-size: 9pt;
}
.pager a { margin: 0 3px; }
.pager strong { color: #008000; }
.pager .dim { color: #999; }
.pager .pgnum {
  width: 3em;
  text-align: center;
  border: 1px solid #A0A0A0;
  padding: 1px 2px;
}
.pager button { padding: 1px 8px; }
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
<header class="page-head">用户列表 | <a href="insert_user.asp" target="mainFrame">增加用户</a></header>
<main>
<form class="search-form" action="userlist.asp" method="get">
  <label for="kw">用户名：</label>
  <input type="text" id="kw" name="kw" size="20" value="<%=Server.HTMLEncode(kw)%>" placeholder="支持模糊查询">
  <button type="submit">搜索</button>
  <%If kw <> "" Then%><a href="userlist.asp">清除条件</a><%End If%>
</form>
<%
If rs.EOF And rs.BOF Then
%>
<p>没有符合条件的用户！</p>
<%
Else
%>
<table>
<thead>
<tr>
  <th>ID</th>
  <th>用户名</th>
  <th>身份</th>
  <th>操作</th>
</tr>
</thead>
<tbody>
<%
    i = 0
    Do While i < PAGE_SIZE And Not rs.EOF
%>
<tr>
  <td><%=rs("id")%></td>
  <td><%=Server.HTMLEncode(rs("用户名") & "")%></td>
  <td><%=Server.HTMLEncode(rs("用户类别") & "")%></td>
  <td>
    <a href="edit_user.asp?id=<%=rs("id")%>">编辑</a> |
    <a class="del" href="dele_user_doing.asp?del_id=<%=rs("id")%>" onclick="return confirm('确定删除用户 <%=Server.HTMLEncode(rs("用户名") & "")%> 吗？');">删除</a>
  </td>
</tr>
<%
        i = i + 1
        rs.MoveNext
    Loop
%>
</tbody>
</table>
<p class="pager">
  合计 <strong><%=totalRecords%></strong> 个用户
<%
If pageNo > 1 Then
%>
  | <a href="<%=pagerBase%>1">首页</a> <a href="<%=pagerBase%><%=pageNo - 1%>">上一页</a>
<%
Else
%>
  | <span class="dim">首页 上一页</span>
<%
End If
%>
  | 第 <input type="text" id="pgnum" class="pgnum" data-max="<%=totalPages%>" value="<%=pageNo%>" onkeydown="if(event.keyCode===13){goPage('<%=pagerBase%>');}"> / <strong><%=totalPages%></strong> 页
<%
If pageNo < totalPages Then
%>
  | <a href="<%=pagerBase%><%=pageNo + 1%>">下一页</a> <a href="<%=pagerBase%><%=totalPages%>">末页</a>
<%
Else
%>
  | <span class="dim">下一页 末页</span>
<%
End If
%>
  | <button type="button" onclick="goPage('<%=pagerBase%>')">跳转</button>
</p>
<%
End If
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing
%>
</main>
<footer style="padding:10px;text-align:center;font-size:9pt;color:#888;">2026 融媒体中心</footer>
</body>
</html>
