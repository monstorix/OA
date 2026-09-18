<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="idalloc.asp" -->
<%
' 标签管理（编辑/管理员）：全站标签的增加、删除、重命名与样式（背景色）编辑
' tags(id, name, color) —— doc_tags(doc_id, tags_id) 以外键关联
' 页面结构与样式与用户列表（userlist.asp）统一：顶部检索 + 表格 + 分页
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用；管理员在管理中心内使用，
' 编辑经导航栏进入时左栏仅显示标签管理一项）
Dim adminCur
adminCur = "tags"

Dim msg, strSql, rs, rsCount
Dim pageNo, i, totalRecords, totalPages
Dim kw, strWhere, strKwUrl, pagerBase
Dim act, actId, actName, actColor, palette, paletteName, i2
Dim cnt
Const PAGE_SIZE = 20
msg = ""

' —— SQL 字面量安全化 ——
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

' LIKE 通配符转义（\ % _ 前加 \，默认转义符即 \）
Function SqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    SqlLike = t
End Function

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
Function TagColor(ByVal c)
    Dim t, j, ch, ok
    t = Trim(c & "")
    If t = "" Then
        TagColor = "#E5ECF9"
        Exit Function
    End If
    ok = True
    For j = 1 To Len(t)
        ch = Mid(t, j, 1)
        If InStr("#0123456789abcdefABCDEF", ch) = 0 Then
            ok = False
            Exit For
        End If
    Next
    If ok And Len(t) <= 7 Then
        TagColor = t
    Else
        TagColor = "#E5ECF9"
    End If
End Function

' 样式色板（供下拉选择）：名称友好展示，选中项以色块背景呈现，值仍为 HEX
paletteName = Array("浅蓝", "米黄", "浅绿", "粉红", "淡紫", "天蓝", "杏色", "浅灰")
palette = Array("#E5ECF9", "#FCF3CF", "#D4EFDF", "#FADBD8", "#E8DAEF", "#D6EAF8", "#FDEBD0", "#EAECEE")

' 同名标签唯一性检查（excludeId 为编辑自身ID，新增传 0；数据库另有唯一索引兜底）
Function TagNameExists(ByVal sName, ByVal excludeId)
    Dim c
    TagNameExists = False
    If sName = "" Then Exit Function
    If excludeId > 0 Then
        Set c = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName) & " AND id<>" & excludeId)
    Else
        Set c = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName))
    End If
    If CLng(c("cnt")) > 0 Then TagNameExists = True
    c.Close
    Set c = Nothing
End Function

' —— 处理操作（完成后回列表并保留检索关键字） ——
' kw 须在操作分支前取值（删除/保存后的重定向会回传该参数）
kw = Trim(Request.QueryString("kw") & "")
act = Request.QueryString("act") & ""
actId = Request.QueryString("id") & ""
If actId = "" Or Not IsNumeric(actId) Then
    actId = 0
Else
    actId = CLng(actId)
End If

Select Case act
    Case "add"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, 0) Then
            msg = "同名标签已存在，请直接使用或换个名称"
        Else
            On Error Resume Next
            ' ID 断层复用：显式分配最小可用ID（doc_tags 引用守卫），无空闲则追加
            conn.Execute "INSERT INTO tags (id, name, color) VALUES (" & _
                         NextFreeId(conn, "tags", "doc_tags", "tags_id") & ", " & _
                         SqlStr(actName) & ", " & SqlStr(actColor) & ")"
            If Err.Number <> 0 Then
                ' 数据库唯一索引兜底（并发场景）
                msg = "同名标签已存在，请直接使用或换个名称"
                On Error GoTo 0
            Else
                On Error GoTo 0
                conn.Close
                Set conn = Nothing
                Response.Redirect "tags.asp?kw=" & Server.URLEncode(actName)
                Response.End
            End If
        End If
    Case "save"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actId = 0 Then
            msg = "未指定标签"
        ElseIf actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, actId) Then
            msg = "同名标签已存在，请换个名称"
        Else
            On Error Resume Next
            conn.Execute "UPDATE tags SET name=" & SqlStr(actName) & ", color=" & SqlStr(actColor) & " WHERE id=" & actId
            If Err.Number <> 0 Then
                msg = "保存失败：标签名称可能已被占用"
                On Error GoTo 0
            Else
                On Error GoTo 0
                conn.Close
                Set conn = Nothing
                Response.Redirect "tags.asp?kw=" & Server.URLEncode(actName)
                Response.End
            End If
        End If
    Case "del"
        If actId = 0 Then
            msg = "未指定标签"
        Else
            ' 先清理稿件关联再删标签：无论外键是否配置级联删除均安全
            conn.Execute "DELETE FROM doc_tags WHERE tags_id=" & actId
            conn.Execute "DELETE FROM tags WHERE id=" & actId
            conn.Close
            Set conn = Nothing
            Response.Redirect "tags.asp?kw=" & Server.URLEncode(kw)
            Response.End
        End If
End Select

' —— 检索与分页 ——
strWhere = ""
If kw <> "" Then strWhere = " WHERE t.name LIKE '%" & SqlLike(kw) & "%'"
strKwUrl = Server.URLEncode(kw)
pagerBase = "tags.asp?kw=" & strKwUrl & "&page="

pageNo = Request.QueryString("page")
If pageNo = "" Or Not IsNumeric(pageNo) Then
    pageNo = 1
Else
    pageNo = CLng(pageNo)
End If
If pageNo < 1 Then pageNo = 1

' 总数：仅需按名称过滤（LEFT JOIN 计数会因一稿多标签放大行数）
Set rsCount = conn.Execute("SELECT COUNT(*) AS cnt FROM tags" & Replace(strWhere, "t.name", "name"))
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + PAGE_SIZE - 1) \ PAGE_SIZE
If totalPages < 1 Then totalPages = 1
If pageNo > totalPages Then pageNo = totalPages
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "标签管理" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">标签管理</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">

    <form class="box" action="tags.asp" method="get" onsubmit="showPageLoading('正在搜索…');">
      <div class="field is-grouped">
        <div class="control">
          <input class="input is-small" type="text" id="kw" name="kw" value="<%=Server.HTMLEncode(kw)%>" placeholder="按名称模糊查询" style="width:220px;">
        </div>
        <div class="control"><button class="button is-small is-link" type="submit">搜索</button></div>
        <%If kw <> "" Then%><div class="control"><a class="button is-small is-light" href="tags.asp">清除条件</a></div><%End If%>
      </div>
    </form>

    <%If msg <> "" Then%>
    <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>

    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
    <thead>
    <tr>
      <th>ID</th>
      <th>预览</th>
      <th>标签名称</th>
      <th>背景色</th>
      <th>使用稿件数</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    ' LEFT JOIN 统计使用数；GROUP BY 保证一标签一行
    strSql = "SELECT t.id, t.name, t.color, COUNT(d.id) AS cnt" & _
             " FROM tags t LEFT JOIN doc_tags dt ON dt.tags_id = t.id" & _
             " LEFT JOIN doc d ON d.id = dt.doc_id" & _
             strWhere & _
             " GROUP BY t.id, t.name, t.color ORDER BY t.id ASC LIMIT " & ((pageNo - 1) * PAGE_SIZE) & ", " & PAGE_SIZE
    Set rs = conn.Execute(strSql)
    If rs.EOF And rs.BOF Then
    %>
    <tr><td colspan="6" class="has-text-grey">没有符合条件的标签！</td></tr>
    <%
    Else
        i = 0
        Do While i < PAGE_SIZE And Not rs.EOF
            cnt = CLng(rs("cnt") & "")   ' 先字符串化再转数字（原误写为 & "0"，导致统计值放大十倍）
    %>
    <form id="fsave<%=rs("id")%>" method="post" action="tags.asp?act=save&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>" onsubmit="showPageLoading('正在保存…');"></form>
    <tr>
      <td><%=rs("id")%></td>
      <td><%Response.Write "<span class=""tag"" style=""background:" & TagColor(rs("color")) & """>" & Server.HTMLEncode(rs("name") & "") & "</span>"%></td>
      <td><input form="fsave<%=rs("id")%>" class="input is-small" type="text" name="name" maxlength="50" value="<%=Server.HTMLEncode(rs("name") & "")%>"></td>
      <td><div class="select is-small"><select form="fsave<%=rs("id")%>" name="color" onchange="document.getElementById('prev<%=rs("id")%>').style.background=this.value;">
    <%
            For i2 = 0 To UBound(palette)
                Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
                If UCase(TagColor(rs("color"))) = UCase(palette(i2)) Then Response.Write " selected"
                Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
            Next
    %>
      </select></div></td>
      <td><%If cnt = 0 Then%><span class="has-text-grey">未使用</span><%Else%><%=cnt%> 篇<%End If%></td>
      <td>
        <button form="fsave<%=rs("id")%>" class="button is-small is-link is-light" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存</span></button>
        <a class="button is-small is-danger is-light" href="tags.asp?act=del&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>" onclick="return confirm('确定删除该标签吗？所有稿件与它的关联将一并移除。');"><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
      </td>
    </tr>
    <%
            i = i + 1
            rs.MoveNext
        Loop
    End If
    rs.Close
    Set rs = Nothing
    ' 列表渲染完毕（其后为静态分页/表单）：释放连接
    conn.Close
    Set conn = Nothing
    %>
    </tbody>
    </table>
    </div>

    <nav class="level">
      <div class="level-left"><div class="level-item"><span class="has-text-grey">合计 <%=totalRecords%> 个标签</span></div></div>
      <div class="level-right"><div class="buttons">
    <%
    If pageNo > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & "1"">首页</a><a class=""button is-small"" href=""" & pagerBase & (pageNo - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & pageNo & """ onkeydown=""if(event.keyCode===13){goPage('" & pagerBase & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If pageNo < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & (pageNo + 1) & """>下一页</a><a class=""button is-small"" href=""" & pagerBase & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & pagerBase & "')"">跳转</button>"
    %>
      </div></div></nav>

    <form class="box" method="post" action="tags.asp?act=add" onsubmit="showPageLoading('正在新增标签…');">
      <div class="field is-grouped is-align-items-center">
        <div class="control"><label class="label is-small mb-0" for="name">新增标签</label></div>
        <div class="control"><input class="input is-small" type="text" id="name" name="name" maxlength="50" placeholder="标签名称"></div>
        <div class="control"><span class="tag prev-add" id="prevAdd">预览</span></div>
        <div class="control"><div class="select is-small"><select name="color" onchange="document.getElementById('prevAdd').style.background=this.value;">
    <%
    For i2 = 0 To UBound(palette)
        Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
        If i2 = 0 Then Response.Write " selected"
        Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
    Next
    %>
        </select></div></div>
        <div class="control"><button class="button is-small is-link" type="submit"><span class="icon is-small"><i data-lucide="plus"></i></span><span>增加</span></button></div>
      </div>
      <p class="help">删除标签会同时解除所有稿件与它的关联；稿件可在编辑页自行挂标签。</p>
    </form>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
<script>
const goPage = (base) => {
  const input = document.getElementById('pgnum');
  let v = parseInt(input.value, 10);
  let max = parseInt(input.getAttribute('data-max'), 10);
  if (isNaN(v) || v < 1) { v = 1; }
  if (isNaN(max) || max < 1) { max = 1; }
  if (v > max) { v = max; }
  showPageLoading('正在加载…');
  location.href = base + v;
};
</script>
</body>
</html>
