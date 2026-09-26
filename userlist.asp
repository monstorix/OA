<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp" -->
<%
' 用户管理列表页（仅管理员）
' 权限模型：记者(jz)-编辑(bj)-管理员(admin) 三级
' 列表仅保留 ID、用户名、身份与操作（编辑/删除），部门、手机等信息已按需求移除
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "users"

Dim strSql, strCountSql, rs, rsCount, pageNo, i, totalRecords, totalPages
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
If kw <> "" Then strWhere = " WHERE username LIKE '%" & SqlLike(kw) & "%'"
strKwUrl = Server.URLEncode(kw)
pagerBase = "userlist.asp?kw=" & strKwUrl & "&page="

' MySQL 原生分页：COUNT(*) 取总数 + LIMIT 偏移,行数 定位当前页，
' 不再依赖 ADO 游标分页（PageSize/AbsolutePage 在 MySQL ODBC 下不可靠）
' 【G3DB 迁移】两查询走 G3DB（g3conn.asp），不可用/失败回退 ADODB 旧路径；
' SQL 文本两路完全一致（LIKE 关键词沿用 SqlLike 字面转义——含 % _ \ 的关键词
' 两路检索语义相同，不做 CONCAT 参数化以免丢失通配符字面量语义）
strCountSql = "SELECT COUNT(*) AS cnt FROM oauser" & strWhere
Set rsCount = Nothing
If g3Ready Then Set rsCount = g3.Query(strCountSql)
If Not g3Ready Or IsEmpty(rsCount) Then
    EnsureConn
    Set rsCount = conn.Execute(strCountSql)
End If
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + PAGE_SIZE - 1) \ PAGE_SIZE
If totalPages < 1 Then totalPages = 1
If pageNo > totalPages Then pageNo = totalPages

Set rs = Nothing
strSql = "SELECT id, username, urole FROM oauser" & strWhere & " ORDER BY id ASC LIMIT " & ((pageNo - 1) * PAGE_SIZE) & ", " & PAGE_SIZE
If g3Ready Then Set rs = g3.Query(strSql)
' Not g3Ready 前置：g3Ready=False 时 rs 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
If Not g3Ready Or IsEmpty(rs) Then
    Set rs = Server.CreateObject("ADODB.Recordset")
    EnsureConn
    rs.Open strSql, conn, 1, 1
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 用户列表" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">管理中心 · 用户列表</h1>
    </div>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
    <%
    ' 一次性操作反馈（flash）：由删除等操作页设置，显示后立即清除
    If Session("flashMsg") & "" <> "" Then
    %>
    <div class="notification <%=Session("flashCls") & ""%> is-light py-2"><%=Server.HTMLEncode(Session("flashMsg") & "")%></div>
    <%
        Session("flashMsg") = ""
        Session("flashCls") = ""
    End If
    %>

    <form class="box" action="userlist.asp" method="get" onsubmit="showPageLoading('正在搜索…');">
      <div class="field is-grouped">
        <div class="control">
          <input class="input is-small" type="text" id="kw" name="kw" value="<%=Server.HTMLEncode(kw)%>" placeholder="按用户名模糊查询" style="width:220px;">
        </div>
        <div class="control"><button class="button is-small is-link" type="submit">搜索</button></div>
        <%If kw <> "" Then%><div class="control"><a class="button is-small is-light" href="userlist.asp">清除条件</a></div><%End If%>
        <div class="control"><a class="button is-small is-link" href="insert_user.asp">增加用户</a></div>
      </div>
    </form>

    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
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
    ' 空态判定用 COUNT 结果（G3DB 结果集为只进游标，不依赖 BOF 属性；
    ' 两查询 WHERE 一致，COUNT=0 即当前条件无用户）
    If totalRecords = 0 Then
    %>
    <tr><td colspan="4" class="has-text-grey">没有符合条件的用户！</td></tr>
    <%
    Else
        i = 0
        Do While i < PAGE_SIZE And Not rs.EOF
            Dim roleCls
            roleCls = "tag is-info is-light"
            If rs("urole") & "" = "管理员" Then roleCls = "tag is-danger is-light"
            If rs("urole") & "" = "编辑" Then roleCls = "tag is-success is-light"
    %>
    <tr>
      <td><%=rs("id")%></td>
      <td><%=Server.HTMLEncode(rs("username") & "")%></td>
      <td><span class="<%=roleCls%>"><%=Server.HTMLEncode(rs("urole") & "")%></span></td>
      <td>
        <a class="button is-small is-link is-light" href="edit_user.asp?id=<%=rs("id")%>"><span class="icon is-small"><i data-lucide="pencil"></i></span><span>编辑</span></a>
        <a class="button is-small is-danger is-light" href="dele_user_doing.asp?del_id=<%=rs("id")%>" data-confirm="确定删除用户 <%=Server.HTMLEncode(rs("username") & "")%> 吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
      </td>
    </tr>
    <%
            i = i + 1
            rs.MoveNext
        Loop
    End If
    %>
    </tbody>
    </table>
    </div>

    <nav class="level">
      <div class="level-left"><div class="level-item"><span class="has-text-grey">合计 <%=totalRecords%> 个用户</span></div></div>
      <div class="level-right"><div class="buttons">
    <%
    If pageNo > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & "1"">首页</a><a class=""button is-small"" href=""" & pagerBase & (pageNo - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & pageNo & """ onkeydown=""if(event.keyCode===13){goPage('" & pagerBase & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If pageNo < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & (pageNo + 1) & """>下一页</a><a class=""button is-small"" href=""" & pagerBase & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & pagerBase & "')"">跳转</button>"
    %>
      </div></div></nav>
    <%
    rs.Close
    Set rs = Nothing
    CloseConn
    Set conn = Nothing
    %>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->

</body>
</html>
