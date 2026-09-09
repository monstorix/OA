<%
' nav.asp — 全站顶部导航（Bulma navbar 公共包含文件，须在 <body> 内包含）
' 会话守卫：Cookie 过期/未登录时整页跳转登录页（框架已取消，不再存在残留导航问题）
If Session("jb") = "" Then
    Response.Redirect "login.asp"
    Response.End
End If
%>
<!--#include file="siteinfo.asp"-->
<nav class="navbar is-fixed-top is-link" role="navigation" aria-label="主要导航">
  <div class="navbar-brand">
    <span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span>
  </div>
  <div class="navbar-menu">
    <div class="navbar-start">
      <a class="navbar-item" href="gjgl.asp">稿件管理</a>
      <a class="navbar-item" href="search.asp">稿件搜索</a>
<%If Session("jb") = "bj" Then%>
      <a class="navbar-item" href="tags.asp">标签管理</a>
<%End If%>
<%If Session("jb") = "admin" Then%>
      <a class="navbar-item" href="admin.asp">管理中心</a>
<%End If%>
    </div>
    <div class="navbar-end">
      <span class="navbar-item"><%=Server.HTMLEncode(Session("user") & "")%></span>
      <a class="navbar-item" href="myinfo.asp">个人信息</a>
      <a class="navbar-item" href="loginout.asp">退出</a>
    </div>
  </div>
</nav>
<!--#include file="pageload.asp"-->
