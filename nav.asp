<%
' nav.asp — 全站顶部导航（Bulma navbar 公共包含文件，须在 <body> 内包含）
' 会话守卫：Cookie 过期/未登录时整页跳转登录页（框架已取消，不再存在残留导航问题）
If Session("jb") = "" Then
    Response.Redirect "login.asp"
    Response.End
End If
%>
<!--#include file="siteinfo.asp"-->
<!-- Lucide 图标库：CDN 优先、vendor 本地后备（defer 不阻塞渲染）；
     DOMContentLoaded 后轮询等待加载完成再统一渲染图标 -->
<script>
window.__initLucide = function () {
  (function wait(n) {
    if (window.lucide) { window.lucide.createIcons(); }
    else if (n < 40) { setTimeout(function () { wait(n + 1); }, 100); }
  })(0);
};
</script>
<script defer src="https://cdn.jsdelivr.net/npm/lucide@0.462.0/dist/umd/lucide.min.js"
  onerror="var s=document.createElement('script');s.defer=true;s.src='vendor/lucide/lucide.min.js';s.onload=window.__initLucide;document.head.appendChild(s);"></script>
<script>document.addEventListener('DOMContentLoaded', window.__initLucide);</script>
<nav class="navbar is-fixed-top is-link" role="navigation" aria-label="主要导航">
  <div class="navbar-brand">
    <span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span>
    <a role="button" class="navbar-burger" aria-label="菜单" aria-expanded="false" data-target="oa-nav-menu" onclick="oaToggleNav(this)">
      <span aria-hidden="true"></span>
      <span aria-hidden="true"></span>
      <span aria-hidden="true"></span>
    </a>
  </div>
  <div class="navbar-menu" id="oa-nav-menu">
    <div class="navbar-start">
      <a class="navbar-item" href="gjgl.asp"><span class="icon is-small mr-1"><i data-lucide="file-text"></i></span>稿件管理</a>
      <a class="navbar-item" href="search.asp"><span class="icon is-small mr-1"><i data-lucide="search"></i></span>稿件搜索</a>
<%If Session("jb") = "bj" Then%>
      <a class="navbar-item" href="tags.asp"><span class="icon is-small mr-1"><i data-lucide="tags"></i></span>标签管理</a>
<%End If%>
<%If Session("jb") = "admin" Then%>
      <a class="navbar-item" href="admin.asp"><span class="icon is-small mr-1"><i data-lucide="settings"></i></span>管理中心</a>
<%End If%>
    </div>
    <div class="navbar-end">
      <span class="navbar-item"><%=Server.HTMLEncode(Session("user") & "")%></span>
      <a class="navbar-item" href="myinfo.asp"><span class="icon is-small mr-1"><i data-lucide="user"></i></span>个人信息</a>
      <a class="navbar-item" href="loginout.asp"><span class="icon is-small mr-1"><i data-lucide="log-out"></i></span>退出</a>
    </div>
  </div>
</nav>
<script>
/* Bulma 原生汉堡交互：切换 is-active 展开收起移动端菜单；
   点击菜单项后自动收起，避免遮住跳转后的页面 */
function oaToggleNav(burger) {
  var menu = document.getElementById(burger.dataset.target);
  var open = burger.classList.toggle('is-active');
  if (menu) menu.classList.toggle('is-active', open);
  burger.setAttribute('aria-expanded', open ? 'true' : 'false');
}
document.addEventListener('click', function (e) {
  if (e.target.closest('#oa-nav-menu .navbar-item')) {
    var burger = document.querySelector('.navbar-burger.is-active');
    if (burger) oaToggleNav(burger);
  }
});
</script>
<!--#include file="pageload.asp"-->
