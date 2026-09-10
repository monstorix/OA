<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<%
' admin.asp — 管理中心 · 总览（仅管理员）
' 集中式管理区主页：站点概况 + 各板块入口；板块切换经左侧竖排导航
' （admin_menu.asp）：站点信息 / 用户管理 / 资源维护（库与组件升级、
' 标签管理、旧稿专栏标签化）。原跳转页职责由 guanli.asp 承担不变。
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim adminCur, cntUsers, cntDocs, cntTags, cntLinks, dbVer, rsC
adminCur = "home"

' 表内计数（表名为本页内部常量，无注入面）
Function CntOf(ByVal tbl)
    Dim r
    Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM " & tbl)
    CntOf = CLng(r("cnt"))
    r.Close
    Set r = Nothing
End Function

cntUsers = CntOf("oauser")
cntDocs = CntOf("doc")
cntTags = CntOf("tags")
cntLinks = CntOf("doc_tags")

Set rsC = conn.Execute("SELECT VERSION() AS v")
dbVer = rsC("v") & ""
rsC.Close
Set rsC = Nothing
conn.Close
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>管理中心</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
        <div class="columns is-multiline mb-2">
          <div class="column is-3-tablet is-3-desktop">
            <div class="card">
              <div class="card-content">
                <p class="heading">用户数</p>
                <p class="title is-3 mb-0"><%=cntUsers%></p>
              </div>
            </div>
          </div>
          <div class="column is-3-tablet is-3-desktop">
            <div class="card">
              <div class="card-content">
                <p class="heading">稿件数</p>
                <p class="title is-3 mb-0"><%=cntDocs%></p>
              </div>
            </div>
          </div>
          <div class="column is-3-tablet is-3-desktop">
            <div class="card">
              <div class="card-content">
                <p class="heading">标签数</p>
                <p class="title is-3 mb-0"><%=cntTags%></p>
              </div>
            </div>
          </div>
          <div class="column is-3-tablet is-3-desktop">
            <div class="card">
              <div class="card-content">
                <p class="heading">稿件挂标数</p>
                <p class="title is-3 mb-0"><%=cntLinks%></p>
              </div>
            </div>
          </div>
        </div>

        <div class="box">
          <h2 class="title is-5">运行环境</h2>
          <table class="table is-fullwidth is-narrow">
            <tbody>
              <tr><th style="width:9em;">站点名称</th><td><%=Server.HTMLEncode(SITE_NAME)%></td></tr>
              <tr><th>数据库版本</th><td><%=Server.HTMLEncode(dbVer)%></td></tr>
            </tbody>
          </table>
        </div>

        <div class="box">
          <h2 class="title is-5">快捷入口</h2>
          <div class="buttons">
            <a class="button is-link is-light" href="admin_site.asp">站点信息</a>
            <a class="button is-link is-light" href="userlist.asp">用户管理</a>
            <a class="button is-link is-light" href="admin_res.asp">库与组件升级</a>
            <a class="button is-link is-light" href="tags.asp">标签管理</a>
            <a class="button is-link is-light" href="fix_doctype.asp">旧稿专栏标签化</a>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
