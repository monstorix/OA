<%@ Language="VBScript" CodePage="65001" %>
<%
' legacy.asp — 旧系统承接落地页（部署到旧 IIS 服务器使用）
' ------------------------------------------------------------------
' 用途：旧系统仅能以 IE 打开；将旧系统的入口（默认首页/登录页）重定向或
'       替换为本页后，IE 用户会看到本引导页，按提示改用现代浏览器访问新系统。
' 部署：将本文件单独复制到旧 IIS 站点目录即可（单文件、零外部依赖、
'       无数据库访问），并修改下方 NEW_SITE_URL 为新系统正式地址。
' 兼容：IE8+（X-UA-Compatible edge 模式）——纯 ES5 脚本、无 flex/grid、
'       无 SVG/HTML5 专有标签、无外部资源，内网离线可用。
' 行为：现代浏览器（非 IE 内核）访问时由服务端直接跳转新系统，不停留；
'       加 ?stay=1 可在本页停留查看（供部署后核对样式）。
' ------------------------------------------------------------------
Option Explicit

' ★★★ 部署前必改：新系统正式访问地址（与页面展示文案同源，改这一处即可） ★★★
Const NEW_SITE_URL = "http://192.168.1.89/login.asp"

' 站点名称（顶部品牌与底部版权行共用，请与新系统「站点信息」保持一致）
Const SITE_NAME = "融媒体稿件系统"

Dim ua, stay, showUrl
ua = Request.ServerVariables("HTTP_USER_AGENT") & ""
stay = Trim(Request.QueryString("stay") & "")

' IE 内核识别：MSIE（IE10 及以下）与 Trident（IE11 已移除 MSIE 标识）；
' 现代 Chrome/Firefox/Edge 均不含两者。非 IE 直接送往新系统，避免无谓停留
If InStr(1, ua, "MSIE", 1) = 0 And InStr(1, ua, "Trident", 1) = 0 And stay <> "1" Then
    Response.Redirect NEW_SITE_URL
    Response.End
End If

Response.Charset = "utf-8"
showUrl = Server.HTMLEncode(NEW_SITE_URL)
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>系统迁移公告 · 请使用现代浏览器访问新系统</title>
<style>
/* IE8+ 安全样式：table-cell 居中、实色背景（无渐变）、无 CSS 变量/flex */
html, body { margin: 0; padding: 0; height: 100%; }
body {
    background-color: #1d5caf;
    font-family: "Microsoft YaHei", "微软雅黑", SimSun, sans-serif;
    color: #333;
    font-size: 14px;
}
.v-wrap { display: table; width: 100%; height: 100%; }
.v-cell { display: table-cell; vertical-align: middle; text-align: center; }
.card {
    display: inline-block;
    *display: inline;
    zoom: 1;
    width: 92%;
    max-width: 560px;
    background-color: #ffffff;
    border: 1px solid #d9e2ef;
    padding: 28px 30px 24px 30px;
    text-align: left;
}
.brand {
    font-size: 15px;
    font-weight: bold;
    color: #ffffff;
    text-align: center;
    letter-spacing: 2px;
    margin-bottom: 18px;
}
h1 {
    font-size: 19px;
    color: #1d5caf;
    margin: 0 0 12px 0;
    border-bottom: 1px solid #e3ebf7;
    padding-bottom: 10px;
}
p.desc { margin: 0 0 12px 0; line-height: 1.8; }
.addr-box {
    background-color: #f0f5fc;
    border: 1px solid #c9d9f0;
    padding: 10px 12px;
    margin: 0 0 14px 0;
    word-break: break-all;
    line-height: 1.6;
}
.addr-box .label { color: #666; display: block; margin-bottom: 4px; }
.addr-box .addr { font-weight: bold; color: #1d5caf; font-size: 15px; }
.btn-row { text-align: center; margin: 18px 0 6px 0; }
a.btn-go {
    display: inline-block;
    *display: inline;
    zoom: 1;
    background-color: #1d5caf;
    color: #ffffff;
    text-decoration: none;
    font-size: 15px;
    font-weight: bold;
    padding: 10px 34px;
    border: 1px solid #16509d;
}
a.btn-go:hover { background-color: #16509d; }
.tips { margin: 14px 0 0 0; padding: 0; }
.tips li { margin: 0 0 6px 0; line-height: 1.7; color: #555; }
.tips b { color: #1d5caf; }
.foot {
    margin-top: 16px;
    border-top: 1px solid #e3ebf7;
    padding-top: 10px;
    font-size: 12px;
    color: #999;
    text-align: center;
}
</style>
</head>
<body>
<div class="v-wrap"><div class="v-cell">

    <div class="brand"><%=SITE_NAME%></div>
    <div class="card">
        <h1>系统迁移公告</h1>
        <p class="desc">因网络搬迁，原位于192.168.1.99上的旧版稿件系统将于近期停用，稿件业务现已整体迁移至<b style="color:#1d5caf;">新版稿件系统</b>。
        </p>
        <div class="addr-box">
            <span class="label">请使用 Chrome、Firefox、Edge 等现代浏览器访问：</span>
            <span class="addr"><%=showUrl%></span>
        </div>
        <div class="btn-row">
            <a class="btn-go" href="<%=showUrl%>">前往新系统 &raquo;</a>
        </div>
        <p><b style="color:#1d5caf;">提示：</b></p>
        <ul class="tips">
            <li><b>IE 浏览器无法进入新系统</b>：点击「前往新系统」按钮仍会回到本页，请先更换为 Chrome、Firefox 或 Edge 浏览器，再打开上方地址；</li>
            <li>若在旧系统页面中操作，会自动跳转到本指引页，属正常现象；</li>
            <li>新系统登录账号与旧系统一致，首次使用可在「个人信息」中修改密码。</li>
        </ul>
        <div class="foot"><%=SITE_NAME%> · 系统迁移指引</div>
    </div>

</div></div>
</body>
</html>
