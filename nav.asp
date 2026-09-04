<%
' nav.asp — 全站横排顶部固定导航（公共包含文件，纯 Session 驱动，不依赖数据库连接）
' 复用于：框架页（guanli.asp 顶部）、独立窗口打开的内容页（如列表另开窗口的 DocEdit）。
' 行为：
'   - 位于框架页时，链接跳转 mainFrame 内容区；
'   - 嵌在内容页内时，跳转当前窗口；
'   - 内容页自身即 mainFrame（顶部导航已存在）时自动隐藏内嵌导航，避免双重显示。
' 管理员（jb=admin）额外显示用户管理入口；右侧为当前用户名与退出。
' 注意：本文件须在 <body> 内被包含。
%>
<style>
#topnav {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 16px;
  background-color: #2B3A67;
  color: #fff;
  font-family: "Microsoft YaHei", SimSun, sans-serif;
  font-size: 10.5pt;
  z-index: 9999;
  box-shadow: 0 1px 4px rgba(0, 0, 0, .25);
}
#topnav a {
  color: #fff;
  text-decoration: none;
  padding: 4px 10px;
}
#topnav a:hover { color: #FFD35C; }
#topnav .tn-left {
  display: flex;
  align-items: center;
  gap: 4px;
}
#topnav .tn-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
#topnav .tn-user {
  color: #CBD5F0;
  font-size: 9pt;
}
#topnav .tn-quit { color: #FF9D9D; }
</style>
<div id="topnav">
  <div class="tn-left">
    <a href="DocEdit.asp" onclick="return goNav('DocEdit.asp')">上传稿件</a>
    <a href="gjgl.asp" onclick="return goNav('gjgl.asp')">稿件管理</a>
    <a href="search.asp" onclick="return goNav('search.asp')">稿件搜索</a>
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
    <a href="tags.asp" onclick="return goNav('tags.asp')">标签管理</a>
<%End If%>
<%If Session("jb") = "admin" Then%>
    <a href="userlist.asp" onclick="return goNav('userlist.asp')">用户管理</a>
<%End If%>
  </div>
  <div class="tn-right">
    <span class="tn-user"><%=Server.HTMLEncode(Session("user") & "")%></span>
    <a class="tn-quit" href="loginout.asp" onclick="top.location.href='loginout.asp';return false;">退出</a>
  </div>
</div>
<script>
// 导航跳转：在框架页内跳 mainFrame 内容区，否则跳转当前窗口
function goNav(url) {
  var f = null;
  try {
    if (window.parent && window.parent !== window) {
      f = window.parent.frames['mainFrame'];
    }
    if (!f && window.frames && window.frames['mainFrame']) {
      f = window.frames['mainFrame'];
    }
  } catch (e) { f = null; }
  if (f) { f.location.href = url; } else { window.location.href = url; }
  return false;
}
// 本页自身即主内容区（顶部导航已存在）时隐藏内嵌导航；独立窗口显示导航并为页面留出顶部空间
(function () {
  try {
    var nav = document.getElementById('topnav');
    if (window.name === 'mainFrame') {
      nav.style.display = 'none';
    } else {
      document.body.style.paddingTop = '44px';
    }
  } catch (e) {}
})();
</script>
