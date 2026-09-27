<%
' nav.asp — 全站顶部导航（Bulma navbar 公共包含文件，须在 <body> 内包含）
' 会话守卫：Cookie 过期/未登录时整页跳转登录页（框架已取消，不再存在残留导航问题）
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
%>
<!--#include file="siteinfo.asp"-->
<nav class="navbar is-fixed-top is-link" role="navigation" aria-label="主要导航">
  <div class="navbar-brand">
    <span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span>
    <% ' 汉堡按钮固定 4 条 span：Bulma 1 的开启态（×）依赖第 1/2 条旋转、3/4 条淡出 %>
    <a role="button" class="navbar-burger" aria-label="菜单" aria-expanded="false" data-target="oa-nav-menu" onclick="oaToggleNav(this)">
      <span aria-hidden="true"></span>
      <span aria-hidden="true"></span>
      <span aria-hidden="true"></span>
      <span aria-hidden="true"></span>
    </a>
  </div>
  <div class="navbar-menu" id="oa-nav-menu">
    <div class="navbar-start">
      <a class="navbar-item" href="gjgl.asp"><span class="icon is-small mr-1"><i data-lucide="file-text"></i></span>稿件管理</a>
      <a class="navbar-item" href="search.asp"><span class="icon is-small mr-1"><i data-lucide="search"></i></span>稿件搜索</a>
      <a class="navbar-item" href="docscore.asp"><span class="icon is-small mr-1"><i data-lucide="clipboard-list"></i></span>稿件计分</a>
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
      <a class="navbar-item" href="rundown.asp"><span class="icon is-small mr-1"><i data-lucide="clapperboard"></i></span>播出串联单</a>
<%End If%>
<% ' 编辑：资源管理入口（内含 标签管理 + 模板与栏目管理 侧栏）；管理员走管理中心 %>
<%If Session("jb") = "bj" Then%>
      <a class="navbar-item" href="tags.asp"><span class="icon is-small mr-1"><i data-lucide="library"></i></span>资源管理</a>
<%End If%>
<%If Session("jb") = "admin" Then%>
      <a class="navbar-item" href="admin.asp"><span class="icon is-small mr-1"><i data-lucide="settings"></i></span>管理中心</a>
<%End If%>
    </div>
    <div class="navbar-end">
      <% ' 用户名即个人信息入口（合并显示，点击进入 myinfo）；退出保持独立 %>
      <a class="navbar-item" href="myinfo.asp" title="个人信息"><span class="icon is-small mr-1"><i data-lucide="user"></i></span><span><%=Server.HTMLEncode(Session("user") & "")%></span></a>
      <a class="navbar-item" href="loginout.asp"><span class="icon is-small mr-1"><i data-lucide="log-out"></i></span><span>退出</span></a>
    </div>
  </div>
</nav>
<script src="js/nav.js?v=20261019"></script>
<!--#include file="pageload.asp"-->
