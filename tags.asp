<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="idalloc.asp" -->
<%
' 标签管理（编辑/管理员）：全站标签的增加、删除、重命名与样式（背景色）编辑
' tags(id, name, color) —— doc_tags(doc_id, tags_id) 以外键关联
' 页面结构与样式与用户列表（userlist.asp）统一：顶部检索 + 表格 + 分页
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "index.asp"
    Response.End
End If

Dim msg, strSql, rs, rsCount
Dim pageNo, i, totalRecords, totalPages
Dim kw, strWhere, strKwUrl, pagerBase
Dim act, actId, actName, actColor, palette, paletteName, i2
Dim cnt
Const PAGE_SIZE = 20
msg = ""

' —— SQL 字面量安全化 ——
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

' 样式色板（供下拉选择）：名称友好展示，选中项以色块背景呈现，值仍为 HEX
paletteName = Array("浅蓝", "米黄", "浅绿", "粉红", "淡紫", "天蓝", "杏色", "浅灰")
palette = Array("#E5ECF9", "#FCF3CF", "#D4EFDF", "#FADBD8", "#E8DAEF", "#D6EAF8", "#FDEBD0", "#EAECEE")

' 同名标签唯一性检查（excludeId 为编辑自身ID，新增传 0；数据库另有唯一索引兜底）
Function TagNameExists(ByVal sName, ByVal excludeId)
    Dim c
    TagNameExists = False
    If sName = "" Then Exit Function
    If excludeId > 0 Then
        Set c = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName) & " AND id<>" & excludeId)
    Else
        Set c = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName))
    End If
    If CLng(c("cnt")) > 0 Then TagNameExists = True
    c.Close
    Set c = Nothing
End Function

' —— 处理操作（完成后回列表并保留检索关键字） ——
' kw 须在操作分支前取值（删除/保存后的重定向会回传该参数）
kw = Trim(Request.QueryString("kw") & "")
act = Request.QueryString("act") & ""
actId = Request.QueryString("id") & ""
If actId = "" Or Not IsNumeric(actId) Then
    actId = 0
Else
    actId = CLng(actId)
End If

Select Case act
    Case "add"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, 0) Then
            msg = "同名标签已存在，请直接使用或换个名称"
        Else
            On Error Resume Next
            ' ID 断层复用：显式分配最小可用ID（doc_tags 引用守卫），无空闲则追加
            conn.Execute "INSERT INTO tags (id, name, color) VALUES (" & _
                         NextFreeId(conn, "tags", "doc_tags", "tags_id") & ", " & _
                         SqlStr(actName) & ", " & SqlStr(actColor) & ")"
            If Err.Number <> 0 Then
                ' 数据库唯一索引兜底（并发场景）
                msg = "同名标签已存在，请直接使用或换个名称"
                On Error GoTo 0
            Else
                On Error GoTo 0
                Response.Redirect "tags.asp?kw=" & Server.URLEncode(actName)
                Response.End
            End If
        End If
    Case "save"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actId = 0 Then
            msg = "未指定标签"
        ElseIf actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, actId) Then
            msg = "同名标签已存在，请换个名称"
        Else
            On Error Resume Next
            conn.Execute "UPDATE tags SET name=" & SqlStr(actName) & ", color=" & SqlStr(actColor) & " WHERE id=" & actId
            If Err.Number <> 0 Then
                msg = "保存失败：标签名称可能已被占用"
                On Error GoTo 0
            Else
                On Error GoTo 0
                Response.Redirect "tags.asp?kw=" & Server.URLEncode(actName)
                Response.End
            End If
        End If
    Case "del"
        If actId = 0 Then
            msg = "未指定标签"
        Else
            ' 先清理稿件关联再删标签：无论外键是否配置级联删除均安全
            conn.Execute "DELETE FROM doc_tags WHERE tags_id=" & actId
            conn.Execute "DELETE FROM tags WHERE id=" & actId
            Response.Redirect "tags.asp?kw=" & Server.URLEncode(kw)
            Response.End
        End If
End Select

' —— 检索与分页 ——
strWhere = ""
If kw <> "" Then strWhere = " WHERE t.name LIKE '%" & SqlLike(kw) & "%'"
strKwUrl = Server.URLEncode(kw)
pagerBase = "tags.asp?kw=" & strKwUrl & "&page="

pageNo = Request.QueryString("page")
If pageNo = "" Or Not IsNumeric(pageNo) Then
    pageNo = 1
Else
    pageNo = CLng(pageNo)
End If
If pageNo < 1 Then pageNo = 1

' 总数：仅需按名称过滤（LEFT JOIN 计数会因一稿多标签放大行数）
Set rsCount = conn.Execute("SELECT COUNT(*) AS cnt FROM tags" & Replace(strWhere, "t.name", "name"))
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + PAGE_SIZE - 1) \ PAGE_SIZE
If totalPages < 1 Then totalPages = 1
If pageNo > totalPages Then pageNo = totalPages
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>标签管理</title>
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
input[type="text"] {
  padding: 2px 4px;
  border: 1px solid #A0A0A0;
  font-size: 10.5pt;
}
select { padding: 2px 4px; border: 1px solid #A0A0A0; font-size: 10.5pt; }
button { padding: 2px 12px; }
.tag {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid rgba(0, 0, 0, .25);
  border-radius: 3px;
  font-size: 9pt;
}
.dim { color: #999; }
.pager {
  margin-top: 12px;
  text-align: right;
  font-size: 9pt;
}
.pager a { margin: 0 3px; }
.pager strong { color: #008000; }
.pager .pgnum {
  width: 3em;
  text-align: center;
  border: 1px solid #A0A0A0;
  padding: 1px 2px;
}
.pager button { padding: 1px 8px; }
.add-row { margin: 12px 0; }
.add-row input[type="text"], .add-row select { margin-right: 4px; }
.hint { color: #888; font-size: 9pt; }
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
<header class="page-head">标签管理</header>
<main>
<form class="search-form" action="tags.asp" method="get">
  <label for="kw">标签名称：</label>
  <input type="text" id="kw" name="kw" size="20" value="<%=Server.HTMLEncode(kw)%>" placeholder="支持模糊查询">
  <button type="submit">搜索</button>
  <%If kw <> "" Then%><a href="tags.asp">清除条件</a><%End If%>
</form>
<%If msg <> "" Then%>
<p style="color:#C00;margin:0 0 10px;"><%=Server.HTMLEncode(msg)%></p>
<%End If%>
<table>
<thead>
<tr>
  <th>ID</th>
  <th>预览</th>
  <th>标签名称</th>
  <th>背景色</th>
  <th>使用稿件数</th>
  <th>操作</th>
</tr>
</thead>
<tbody>
<%
' 统计使用数：额外 LEFT JOIN doc 后 COUNT(d.id)，
' 只统计真实存在的稿件（排除指向已删稿件的孤儿关联），GROUP BY 保证一标签一行
strSql = "SELECT t.id, t.name, t.color, COUNT(d.id) AS cnt" & _
         " FROM tags t LEFT JOIN doc_tags dt ON dt.tags_id = t.id" & _
         " LEFT JOIN doc d ON d.id = dt.doc_id" & _
         strWhere & _
         " GROUP BY t.id, t.name, t.color ORDER BY t.id ASC LIMIT " & ((pageNo - 1) * PAGE_SIZE) & ", " & PAGE_SIZE
Set rs = conn.Execute(strSql)
If rs.EOF And rs.BOF Then
%>
<tr><td colspan="6">没有符合条件的标签！</td></tr>
<%
Else
    i = 0
    Do While i < PAGE_SIZE And Not rs.EOF
        cnt = CLng(rs("cnt"))
%>
<form id="fsave<%=rs("id")%>" method="post" action="tags.asp?act=save&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>"></form>
<tr>
  <td><%=rs("id")%></td>
  <td><span class="tag" id="prev<%=rs("id")%>" style="background:<%=TagColor(rs("color"))%>;"><%=Server.HTMLEncode(rs("name") & "")%></span></td>
  <td><input form="fsave<%=rs("id")%>" type="text" name="name" size="16" maxlength="50" value="<%=Server.HTMLEncode(rs("name") & "")%>"></td>
  <td><select form="fsave<%=rs("id")%>" name="color" onchange="document.getElementById('prev<%=rs("id")%>').style.background=this.value;">
<%
        For i2 = 0 To UBound(palette)
            Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
            If UCase(TagColor(rs("color"))) = UCase(palette(i2)) Then Response.Write " selected"
            Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
        Next
%>
  </select></td>
  <td><%=cnt%> 篇</td>
  <td>
    <button form="fsave<%=rs("id")%>" type="submit">保存</button>
    <a class="del" href="tags.asp?act=del&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>" onclick="return confirm('确定删除该标签吗？所有稿件与它的关联将一并移除。');">删除</a>
  </td>
</tr>
<%
        i = i + 1
        rs.MoveNext
    Loop
End If
rs.Close
Set rs = Nothing
%>
</tbody>
</table>
<p class="pager">
  合计 <strong><%=totalRecords%></strong> 个标签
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
<form class="add-row" method="post" action="tags.asp?act=add">
  <label for="name">新增标签：</label>
  <input type="text" id="name" name="name" size="16" maxlength="50">
  <%Response.Write "<span class=""tag"" id=""prevAdd"" style=""background:" & palette(0) & """>预览</span>"%>
  <select name="color" onchange="document.getElementById('prevAdd').style.background=this.value;">
<%
For i2 = 0 To UBound(palette)
    Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
    If i2 = 0 Then Response.Write " selected"
    Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
Next
%>
  </select>
  <button type="submit">增加</button>
  <span class="hint">（删除标签会同时解除所有稿件与它的关联；稿件可在编辑页自行挂标签）</span>
</form>
</main>
<footer style="padding:10px;text-align:center;font-size:9pt;color:#888;">2026 融媒体中心</footer>
</body>
</html>
