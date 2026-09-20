<% @language="vbscript" %>
<!--#include file="siteinfo.asp"-->
<%
' 浏览器门禁：IE 内核统一送往承接引导页（与 conn.asp/login.asp 同口径）
Dim ieGateUA
ieGateUA = Request.ServerVariables("HTTP_USER_AGENT") & ""
If InStr(1, ieGateUA, "MSIE", 1) > 0 Or InStr(1, ieGateUA, "Trident", 1) > 0 Then
    Response.Redirect "legacy.asp"
    Response.End
End If
%>
<%
' notfound.asp — 记录不存在统一提示页（无数据库依赖）
' 由各业务页在按 ID 定位记录失败时重定向至此，替代早期"裸文本输出到
' 空白页"的做法（DocEdit 稿件 / edit_user 用户等）。
' 参数：t — 记录类型词（doc=稿件 / user=用户，缺省为"记录"）
Dim nfT
Select Case Request.QueryString("t") & ""
    Case "doc"  : nfT = "稿件"
    Case "user" : nfT = "用户"
    Case Else   : nfT = "记录"
End Select
pageTitle = "未找到" & nfT
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-4">
  <div class="container">
    <div class="columns is-centered">
      <div class="column is-10-tablet is-7-desktop">
        <div class="box has-text-centered py-5">
          <span class="icon is-large has-text-warning"><i data-lucide="file-question"></i></span>
          <h1 class="title is-5 mt-3 mb-1">未找到指定<%=nfT%></h1>
          <p class="help mb-0">该<%=nfT%>可能已被删除，或链接有误。</p>
          <div class="buttons is-centered mt-4 mb-1">
            <a class="button" href="javascript:history.back();">
              <span class="icon is-small"><i data-lucide="arrow-left"></i></span><span>返回上一页</span>
            </a>
            <a class="button is-link" href="gjgl.asp">
              <span class="icon is-small"><i data-lucide="inbox"></i></span><span>返回稿件库</span>
            </a>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>
<!--#include file="pagefoot.asp"-->
</body>
</html>
