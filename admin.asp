<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>管理首页</title>
<style>
body {
  margin: 0;
  padding-top: 80px;
  text-align: center;
  font-family: SimSun, sans-serif;
  font-size: 9pt;
}
</style>
</head>
<body>
<p><%=Server.HTMLEncode(Session("user") & "")%>，欢迎回来！请点选菜单选择您的操作！</p>
<footer style="padding:10px;text-align:center;font-size:9pt;color:#888;">2026 融媒体中心</footer>
</body>
</html>
