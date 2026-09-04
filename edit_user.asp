<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="Md5.inc" -->
<%
' 编辑用户（仅管理员）
' 仅保留：ID 显示、用户名修改、身份变更（记者/编辑/管理员）、密码修改（留空不修改）
If Session("jb") <> "admin" Then
    Response.Redirect "index.asp"
    Response.End
End If

Dim editId, strSql, rs, msg
Dim userName, userClass, isLegacy
msg = ""

' SQL 字符串字面量安全化（\ 与 ' 均为 MySQL 转义字符，统一加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

editId = Request.QueryString("id")
If editId = "" Or Not IsNumeric(editId) Then
    Response.Redirect "userlist.asp"
    Response.End
Else
    editId = CLng(editId)
End If

If Request.QueryString("doing") = "save" Then
    userName  = Trim(Request.Form("user_name") & "")
    userClass = Trim(Request.Form("user_class") & "")
    If userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员" Then userClass = "记者"

    If userName = "" Then
        msg = "用户名不能为空"
    ElseIf InStr(userName, "'") > 0 Or InStr(userName, "&") > 0 Then
        msg = "用户名不能包含 ' 与 & 字符"
    Else
        Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE 用户名=" & SqlStr(userName) & " AND id<>" & editId)
        If CLng(rs("cnt")) > 0 Then
            msg = "该用户名已被其他用户占用"
        Else
            strSql = "UPDATE oauser SET 用户名=" & SqlStr(userName) & ", 用户类别=" & SqlStr(userClass)
            Dim newPass
            newPass = Trim(Request.Form("new_pass") & "")
            If newPass <> "" Then strSql = strSql & ", 密码=" & SqlStr(UCase(md5(newPass)))
            strSql = strSql & " WHERE id=" & editId
            conn.Execute strSql
            msg = "保存成功"
        End If
        rs.Close
        Set rs = Nothing
    End If
End If

' 读取当前资料
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open "SELECT id, 用户名, 用户类别 FROM oauser WHERE id=" & editId, conn, 1, 1
If rs.EOF Then
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
    Response.Write "未发现指定用户"
    Response.End
End If
userName = rs("用户名") & ""
userClass = rs("用户类别") & ""
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing

' 历史角色（总监/副总/制片人/责任编辑）不属于新三级模型，提示管理员重新设置
isLegacy = (userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员")
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>用户管理 - 编辑用户</title>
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
form.user-form {
  margin: 0;
  padding: 10px 14px;
  border: 1px solid #3366CC;
  max-width: 480px;
}
.user-form .row { margin: 8px 0; }
.user-form label {
  display: inline-block;
  width: 90px;
  text-align: right;
  margin-right: 6px;
  font-weight: bold;
}
.user-form input[type="text"],
.user-form input[type="password"],
.user-form select {
  padding: 2px 4px;
  border: 1px solid #A0A0A0;
  font-size: 10.5pt;
}
.user-form input[readonly] { background-color: #F0F0F0; }
.user-form button { padding: 3px 16px; margin-left: 96px; }
.msg { color: #C00; margin: 10px 0; }
.msg-ok { color: #008000; margin: 10px 0; }
.hint { color: #888; font-size: 9pt; }
</style>
</head>
<body>
<!--#include file="nav.asp"-->
<header class="page-head">编辑用户</header>
<main>
<form class="user-form" action="edit_user.asp?doing=save&amp;id=<%=editId%>" method="post">
  <div class="row">
    <label for="user_id">用户 ID：</label>
    <input type="text" id="user_id" size="10" value="<%=editId%>" readonly>
  </div>
  <div class="row">
    <label for="user_name">用户名：</label>
    <input type="text" id="user_name" name="user_name" size="24" value="<%=Server.HTMLEncode(userName)%>">
  </div>
  <div class="row">
    <label for="user_class">身　　份：</label>
    <select id="user_class" name="user_class">
      <option value="记者"<%If userClass = "记者" Then%> selected<%End If%>>记者</option>
      <option value="编辑"<%If userClass = "编辑" Then%> selected<%End If%>>编辑</option>
      <option value="管理员"<%If userClass = "管理员" Then%> selected<%End If%>>管理员</option>
    </select>
  </div>
  <div class="row">
    <label for="new_pass">新密码：</label>
    <input type="password" id="new_pass" name="new_pass" size="25" placeholder="留空则不修改密码">
  </div>
  <div class="row">
    <button type="submit">保存</button>
  </div>
</form>
<%If isLegacy Then%>
<p class="msg">当前身份“<%=Server.HTMLEncode(userClass)%>”属于历史角色，保存后将转为上面选择的三级身份。</p>
<%End If%>
<%If msg <> "" Then%>
<p class="<%If msg = "保存成功" Then%>msg-ok<%Else%>msg<%End If%>"><%=Server.HTMLEncode(msg)%></p>
<%End If%>
</main>
<footer style="padding:10px;text-align:center;font-size:9pt;color:#888;">2026 融媒体中心</footer>
</body>
</html>
