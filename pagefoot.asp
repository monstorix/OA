<%
' pagefoot.asp — 全站公共页脚包含（须在各页 </body> 前引用）
' 站点名取自 siteinfo.asp 的 SITE_NAME（nav.asp 已引入该常量；savedoc/delDoc
' 等不含导航的页面也已各自引入 siteinfo）
%>
<footer class="footer"><div class="content has-text-centered">© 2026 <%=Server.HTMLEncode(SITE_NAME & "")%></div></footer>
