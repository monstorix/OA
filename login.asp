<!--#include file="siteinfo.asp"-->
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录 - <%=Server.HTMLEncode(SITE_NAME)%></title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body>
<!--#include file="pageload.asp"-->
<section class="hero is-fullheight is-link is-bold">
  <div class="hero-head">
    <nav class="navbar">
      <div class="container">
        <div class="navbar-brand"><span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span></div>
      </div>
    </nav>
  </div>
  <div class="hero-body">
    <div class="container">
      <div class="columns is-centered">
        <div class="column is-5-tablet is-4-desktop">
          <form method="post" action="loginsave.asp" class="box" onsubmit="showPageLoading('正在验证登录信息…');">
            <h1 class="title is-4 has-text-centered has-text-grey-darker">用户登录</h1>
            <div class="field">
              <label class="label is-small" for="login-name">用户名</label>
              <div class="control"><input class="input is-small" type="text" id="login-name" name="name" maxlength="20" placeholder="请输入用户名" autocomplete="username" required></div>
            </div>
            <div class="field">
              <label class="label is-small" for="login-pass">密码</label>
              <div class="control"><input class="input is-small" type="password" id="login-pass" name="pass" maxlength="32" placeholder="请输入密码" autocomplete="current-password" required></div>
            </div>
            <button class="button is-link is-fullwidth" type="submit">登 录</button>
          </form>
        </div>
      </div>
    </div>
  </div>
  <div class="hero-foot">
    <div class="content has-text-centered has-text-white-ter pb-3">2026 Made With GLM and Hododo</div>
  </div>
</section>
</body>
</html>
