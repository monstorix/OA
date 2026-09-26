<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<%
' admin.asp — 管理中心 · 总览（仅管理员）
' 集中式管理区主页：站点概况 + 各板块入口；板块切换经左侧竖排导航
' （admin_menu.asp）：站点信息 / 用户管理 / 资源维护（库与组件升级、
' 标签管理、旧稿专栏标签化）。原跳转页职责由 guanli.asp 承担不变。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

Dim adminCur, cntUsers, cntDocs, cntTags, cntLinks, dbVer, rsC
adminCur = "home"

' 【G3DB 迁移】字面 SQL 只读查询统一经 Q()：G3DB 优先，失败回退 ADODB
' （SQL 文本两路完全一致；SQL 均为本页内部常量或 CLng 守卫的 id，无注入面）
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then
        EnsureConn
        Set r = conn.Execute(sql)
    End If
    Set Q = r
End Function

' 表内计数（表名为本页内部常量，无注入面）
Function CntOf(ByVal tbl)
    Dim r
    Set r = Q("SELECT COUNT(*) AS cnt FROM " & tbl)
    CntOf = CLng(r("cnt"))
    r.Close
    Set r = Nothing
End Function

cntUsers = CntOf("oauser")
cntDocs = CntOf("doc")
cntTags = CntOf("tags")
cntLinks = CntOf("doc_tags")

Set rsC = Q("SELECT VERSION() AS v")
dbVer = rsC("v") & ""
rsC.Close
Set rsC = Nothing
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
CloseConn
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">管理中心</h1>
    </div>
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

        <%
        ' 新站引导：仅当关键数据尚未建立时显示（全部就绪则自动隐藏）
        If cntTags = 0 Or cntUsers <= 1 Or cntDocs = 0 Then
        %>
        <div class="box mb-2" style="border-left: 4px solid #3584e4;">
          <h2 class="title is-5 mb-1">开始使用</h2>
          <p class="help mb-2">完成以下初始化步骤后，本引导将自动消失。</p>
          <div class="steps is-flex is-flex-direction-column" style="gap:.5rem;">
            <%If cntUsers <= 1 Then%>
            <a class="is-flex is-align-items-center" href="userlist.asp" style="color:inherit;">
              <span class="tag is-info is-light mr-2">第 1 步</span>
              <span>在 <strong>用户管理</strong> 中添加记者、编辑账号（成员可在「个人信息」自助修改用户名与密码）</span>
              <span class="has-text-link ml-auto">→</span>
            </a>
            <%End If%>
            <%If cntTags = 0 Then%>
            <a class="is-flex is-align-items-center" href="tags.asp" style="color:inherit;">
              <span class="tag is-info is-light mr-2">第 2 步</span>
              <span>在 <strong>标签管理</strong> 中建立常用稿件标签（如：时政、民生、专题），便于稿件归类检索</span>
              <span class="has-text-link ml-auto">→</span>
            </a>
            <%End If%>
            <%If cntDocs = 0 Then%>
            <a class="is-flex is-align-items-center" href="gjgl.asp" style="color:inherit;">
              <span class="tag is-info is-light mr-2">第 3 步</span>
              <span>到 <strong>稿件库</strong> 上传第一篇稿件（页面标题旁的「上传稿件」按钮）</span>
              <span class="has-text-link ml-auto">→</span>
            </a>
            <%End If%>
          </div>
        </div>
        <%End If%>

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
            <a class="button is-link is-light" href="admin_site.asp"><span class="icon is-small"><i data-lucide="globe"></i></span><span>站点信息</span></a>
            <a class="button is-link is-light" href="userlist.asp"><span class="icon is-small"><i data-lucide="users"></i></span><span>用户管理</span></a>
            <a class="button is-link is-light" href="admin_res.asp"><span class="icon is-small"><i data-lucide="package"></i></span><span>库与组件升级</span></a>
            <a class="button is-link is-light" href="admin_migrate.asp"><span class="icon is-small"><i data-lucide="arrow-right-left"></i></span><span>迁移数据体检</span></a>
            <a class="button is-link is-light" href="tags.asp"><span class="icon is-small"><i data-lucide="tags"></i></span><span>标签管理</span></a>
            <a class="button is-link is-light" href="rundown_tpl.asp"><span class="icon is-small"><i data-lucide="layout-template"></i></span><span>模板与栏目管理</span></a>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
