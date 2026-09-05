<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>系统首页</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">系统首页</h1>
    <p><%=Server.HTMLEncode(Session("user") & "")%>，欢迎回来！请点选顶部菜单选择您的操作。</p>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 那坡县融媒体中心</div></footer>
</body>
</html>
