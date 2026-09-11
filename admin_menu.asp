<%
' admin_menu.asp — 管理中心左侧竖排导航（Bulma menu，宿主页两栏布局的左栏）
' 宿主页须先给 adminCur 赋值（当前项 key），再包含本文件；宿主页均为
' Option Explicit（conn.asp 声明生效），adminCur 须在宿主页 Dim。
' 权限：管理员显示全部板块；编辑仅显示 标签管理（tags.asp 保持编辑可用，
' 其余板块仍为管理员专属，宿主页各自的守卫兜底）。
Dim adminIsAdm
adminIsAdm = (Session("jb") = "admin")
%>
<aside class="menu">
<%If adminIsAdm Then%>
          <p class="menu-label">管理中心</p>
          <ul class="menu-list">
            <li><a href="admin.asp"<%If adminCur = "home" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="layout-dashboard"></i></span>总览</a></li>
            <li><a href="admin_site.asp"<%If adminCur = "site" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="globe"></i></span>站点信息</a></li>
            <li><a href="userlist.asp"<%If adminCur = "users" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="users"></i></span>用户管理</a></li>
          </ul>
          <p class="menu-label">资源维护</p>
          <ul class="menu-list">
            <li><a href="admin_res.asp"<%If adminCur = "res" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="package"></i></span>库与组件升级</a></li>
            <li><a href="admin_migrate.asp"<%If adminCur = "migrate" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="arrow-right-left"></i></span>迁移数据体检</a></li>
            <li><a href="tags.asp"<%If adminCur = "tags" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="tags"></i></span>标签管理</a></li>
            <li><a href="fix_doctype.asp"<%If adminCur = "fix" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="wand-2"></i></span>旧稿专栏标签化</a></li>
          </ul>
<%Else%>
          <p class="menu-label">标签管理</p>
          <ul class="menu-list">
            <li><a href="tags.asp"<%If adminCur = "tags" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="tags"></i></span>标签管理</a></li>
          </ul>
<%End If%>
</aside>
