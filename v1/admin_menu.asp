<%
' admin_menu.asp — 侧栏竖排导航（Bulma menu，宿主页两栏布局的左栏）
' 宿主页须先给 adminCur 赋值（当前项 key），再包含本文件；宿主页均为
' Option Explicit（conn.asp 声明生效），adminCur 须在宿主页 Dim。
' 两类菜单：编辑（bj）= 资源管理简化菜单（标签管理 + 模板与栏目管理）；
' 管理员 = 管理中心完整菜单。宿主页守卫自备。
%>
<%If Session("jb") = "bj" Then%>
<aside class="menu">
          <p class="menu-label">资源管理</p>
          <ul class="menu-list">
            <li><a href="tags.asp"<%If adminCur = "tags" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="tags"></i></span>标签管理</a></li>
            <li><a href="rundown_tpl.asp"<%If adminCur = "tpl" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="layout-template"></i></span>模板与栏目管理</a></li>
          </ul>
</aside>
<%Else%>
<aside class="menu">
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
            <li><a href="rundown_tpl.asp"<%If adminCur = "tpl" Then%> class="is-active"<%End If%>><span class="icon is-small mr-1"><i data-lucide="layout-template"></i></span>模板与栏目管理</a></li>
          </ul>
</aside>
<%End If%>
