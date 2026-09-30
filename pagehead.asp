<%
' pagehead.asp — 全站公共 <head> 包含（须在各页 <head> 内引用）
' 约定：引用前由宿主页赋值 pageTitle（页面标题字符串）
' 统一提供：charset、viewport（移动端适配必需）、标题、Bulma（CDN+本地后备）、
'           site.css、Lucide 图标库（CDN+本地后备，DOMContentLoaded 后渲染）
%>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title><%=Server.HTMLEncode(pageTitle & "")%></title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<% ' site.css 带版本参数：改动样式后递增 v 即强制全员刷新缓存 %>
<link rel="stylesheet" href="css/site.css?v=20261101">
<script src="js/ui.js?v=20260923-2"></script>
<% ' lucide-init.js 必须同步执行（勿加 defer）：下方内联脚本在解析期注册
   ' DOMContentLoaded 监听，defer 会导致注册时 __initLucide 尚未定义而失效 %>
<script src="js/lucide-init.js?v=20261019"></script>
<script defer src="https://cdn.jsdelivr.net/npm/lucide@0.462.0/dist/umd/lucide.min.js"
  onerror="var s=document.createElement('script');s.defer=true;s.src='vendor/lucide/lucide.min.js';s.onload=window.__initLucide;document.head.appendChild(s);"></script>
<script>document.addEventListener('DOMContentLoaded', function () { if (window.__initLucide) window.__initLucide(); });</script>
