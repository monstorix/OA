<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录 - 融媒体中心稿件系统</title>
<style>
* { box-sizing: border-box; }
html, body {
  height: 100%;
  margin: 0;
  font-family: "Microsoft YaHei", SimSun, sans-serif;
  font-size: 10.5pt;
  background-color: #F0F2F5;
}
.login-wrap {
  height: 100%;
  display: flex;
  flex-direction: column;
}
.login-head {
  height: 44px;
  background-color: #2B3A67;
  color: #fff;
  display: flex;
  align-items: center;
  padding: 0 16px;
  font-weight: bold;
  box-shadow: 0 1px 4px rgba(0, 0, 0, .25);
}
.login-main {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}
.login-box {
  width: 320px;
  background: #fff;
  border: 1px solid #DADADA;
  border-radius: 4px;
  padding: 28px 32px 24px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, .08);
}
.login-box h1 {
  margin: 0 0 20px;
  font-size: 14pt;
  text-align: center;
  color: #2B3A67;
}
.login-box label {
  display: block;
  margin: 12px 0 4px;
  font-size: 9pt;
  color: #666;
}
.login-box input[type="text"],
.login-box input[type="password"] {
  width: 100%;
  height: 32px;
  padding: 0 8px;
  border: 1px solid #A0A0A0;
  font-size: 10.5pt;
  font-family: inherit;
}
.login-box input:focus {
  outline: none;
  border-color: #2B3A67;
}
.login-box button {
  width: 100%;
  height: 36px;
  margin-top: 20px;
  border: 0;
  background-color: #2B3A67;
  color: #fff;
  font-size: 10.5pt;
  font-family: inherit;
  cursor: pointer;
}
.login-box button:hover { background-color: #3A4C85; }
.site-foot {
  text-align: center;
  padding: 12px;
  font-size: 9pt;
  color: #999;
}
</style>
</head>
<body>
<div class="login-wrap">
  <div class="login-head">融媒体中心稿件系统</div>
  <div class="login-main">
    <form method="post" action="loginsave.asp" class="login-box">
      <h1>用户登录</h1>
      <label for="login-name">用户名</label>
      <input type="text" id="login-name" name="name" maxlength="20" placeholder="请输入用户名" autocomplete="username" required>
      <label for="login-pass">密码</label>
      <input type="password" id="login-pass" name="pass" maxlength="32" placeholder="请输入密码" autocomplete="current-password" required>
      <button type="submit">登 录</button>
    </form>
  </div>
  <div class="site-foot">2026 融媒体中心</div>
</div>
</body>
</html>
