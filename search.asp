<% @language="vbscript" %>
<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<%
' 稿件搜索页
' 说明：原页面依赖 SelectDate.asp 的 IE 日历控件，现改用 HTML5 原生 <input type="date">；
' 原通过 session("Sql") 传递整条 SQL 翻页，现仅保存 WHERE 条件，配合 MySQL LIMIT 分页
If Session("jb") = "" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim strSql, rs, rsCount, iLoop
Dim iPageNum, iRowsPerPage, totalRecords, totalPages, strWhere
Dim kw, jzmc, gjdata, docdata, docdataks, docdatajs, tagid
Dim rowId, docTitle, docSubmit, docPlay, docReporter
Dim docTags, rsT, docType

' 转义单引号，防止用户输入破坏 SQL 结构（MySQL/SQLite 通用写法）
Function SqlStr(s)
    SqlStr = Replace(Trim(s & ""), "'", "''")
End Function

' 截断文本并做 HTML 转义
Function CutText(s, n)
    s = CStr(s & "")
    If Len(s) > n Then
        CutText = Server.HTMLEncode(Left(s, n)) & "..."
    Else
        CutText = Server.HTMLEncode(s)
    End If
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

If IsNumeric(Request.QueryString("iPageNum")) Then
    iPageNum = CLng(Request.QueryString("iPageNum"))
Else
    iPageNum = 1
End If
If iPageNum < 1 Then iPageNum = 1

iRowsPerPage = 20

' 构建查询条件：
'   表单提交（ssxs=shi 且非翻页回传）→ 依据表单值生成条件并保存到 Session
'   翻页回传（sffy=shi）→ 复用 Session 中的条件
'   直接访问 → 空条件（WHERE 1=2，沿用原有"未搜索不显示结果"的行为）
If Request("ssxs") = "shi" And Request("sffy") <> "shi" Then
    strWhere = " WHERE 1=1"
    kw = SqlStr(Request.Form("keyword"))
    If kw <> "" Then strWhere = strWhere & " AND DocTitle LIKE '%" & kw & "%'"
    jzmc = SqlStr(Request.Form("jzmc"))
    If jzmc <> "" Then strWhere = strWhere & " AND Reporter IN (SELECT id FROM oauser WHERE 用户名='" & jzmc & "')"
    ' 标签筛选：选中的标签须挂在该稿件上（doc_tags 关联子查询；
    ' doc_tags 无 id 列，外层 id 无歧义）
    tagid = Trim(Request.Form("tagid") & "")
    If tagid <> "" And IsNumeric(tagid) Then strWhere = strWhere & " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & CLng(tagid) & ")"
    ' 稿件类型筛选：0=全平台（电视） 1=新媒
    tagid = Trim(Request.Form("docType") & "")
    If tagid = "0" Or tagid = "1" Then strWhere = strWhere & " AND d.type=" & tagid
    gjdata = SqlStr(Request.Form("gjdata"))
    If gjdata <> "" Then strWhere = strWhere & " AND gjdata='" & gjdata & "'"
    docdata = SqlStr(Request.Form("docdata"))
    If docdata <> "" Then strWhere = strWhere & " AND Docdata LIKE '%" & docdata & "%'"
    docdataks = SqlStr(Request.Form("docdataks"))
    docdatajs = SqlStr(Request.Form("docdatajs"))
    If docdataks <> "" And docdatajs <> "" Then
        strWhere = strWhere & " AND Docdata >= '" & docdataks & "' AND Docdata <= '" & docdatajs & "'"
    End If
    Session("SearchWhere") = strWhere
ElseIf Request("sffy") = "shi" Then
    strWhere = Session("SearchWhere") & ""
Else
    strWhere = " WHERE 1=2"
    Session("SearchWhere") = strWhere
End If

' MySQL 原生分页：COUNT(*) 取总数，LIMIT 偏移,行数 定位当前页。
' 主表别名 d 与列表查询一致——strWhere 中的 d.id（标签筛选）在此才能正确解析
' （doc 与 oauser JOIN 后均有 id 列，不加别名会报 Column 'id' is ambiguous）
strSql = "SELECT COUNT(*) AS cnt FROM doc d" & strWhere
Set rsCount = conn.Execute(strSql)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + iRowsPerPage - 1) \ iRowsPerPage
If totalPages < 1 Then totalPages = 1
If iPageNum > totalPages Then iPageNum = totalPages

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示
strSql = "SELECT d.*, u.用户名 AS reporterName, d.type+0 AS typeNum FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere & " ORDER BY d.id DESC LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open strSql, conn, 1, 1
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>稿件搜索</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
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
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">稿件搜索</h1>

    <form action="search.asp?ssxs=shi" method="post" onsubmit="if (!jcDoc()) return false; showPageLoading('正在检索…');">
      <div class="box">
        <div class="columns is-multiline is-mobile">
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">稿件标题</label>
              <div class="control"><input class="input is-small" type="text" name="keyword" placeholder="支持模糊查询"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">记者名称</label>
              <div class="control"><input class="input is-small" type="text" name="jzmc"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">稿件类型</label>
              <div class="control select is-small" style="width:100%;">
                <select name="docType" style="width:100%;">
                  <option value="">全部</option>
                  <option value="0">全平台（电视）</option>
                  <option value="1">新媒</option>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">标签</label>
              <div class="control select is-small" style="width:100%;">
                <select name="tagid" style="width:100%;">
                  <option value="">全部</option>
<%
' 全站标签供下拉筛选
Set rsT = conn.Execute("SELECT id, name FROM tags ORDER BY id ASC")
Do While Not rsT.EOF
    Response.Write "<option value=""" & CLng(rsT("id")) & """>" & Server.HTMLEncode(rsT("name") & "") & "</option>"
    rsT.MoveNext
Loop
rsT.Close
Set rsT = Nothing
%>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">播出时间</label>
              <div class="control"><input class="input is-small" type="date" name="gjdata"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">提交时间</label>
              <div class="control"><input class="input is-small" type="date" name="docdata"></div>
            </div>
          </div>
          <div class="column is-6">
            <div class="field">
              <label class="label is-small">提交时间段</label>
              <div class="control is-flex is-align-items-center">
                <input class="input is-small" type="date" name="docdataks">
                <span class="mx-2">--</span>
                <input class="input is-small" type="date" name="docdatajs">
              </div>
            </div>
          </div>
        </div>
        <div class="field is-grouped">
          <div class="control"><button class="button is-link" type="submit">提交查询</button></div>
          <div class="control"><button class="button" type="reset">重置条件</button></div>
        </div>
      </div>
    </form>

    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
    <thead>
    <tr>
      <th>记录号</th>
      <th>稿件标题</th>
      <th>类型</th>
      <th>标签</th>
      <th>记者</th>
      <th>播出时间</th>
      <th>提交时间</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    iLoop = 1
    Do While (Not rs.EOF) And (iLoop <= iRowsPerPage)
        rowId       = rs("id")
        docTitle    = rs("DocTitle") & ""
        docSubmit   = rs("Docdata") & ""
        docPlay     = rs("gjdata") & ""
        docReporter = rs("reporterName") & ""
        If docReporter = "" Then docReporter = "未知记者"
        ' 稿件类型：0=全平台（电视） 1=新媒（历史行 NULL 视为全平台）
        docType = rs("typeNum") & ""
        If docType = "" Then
            docType = 0
        Else
            docType = CLng(docType)
        End If
        If docType <> 0 And docType <> 1 Then docType = 0
    %>
    <tr>
      <td><%=rowId%></td>
      <td><%=CutText(docTitle, 20)%></td>
      <td><%If docType = 1 Then%><span class="tag is-warning is-light">新媒</span><%Else%><span class="tag is-info is-light">全平台</span><%End If%></td>
      <td><%
          ' 标签：每行单独小查询取回（避免主查询 JOIN 撑爆分页行数）
          docTags = ""
          Set rsT = conn.Execute("SELECT t.name, t.color FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id=" & CLng(rowId) & " ORDER BY t.id")
          Do While Not rsT.EOF
              docTags = docTags & "<span class=""tag"" style=""background:" & TagColor(rsT("color")) & """>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
              rsT.MoveNext
          Loop
          rsT.Close
          Set rsT = Nothing
          Response.Write docTags
      %></td>
      <td><%=CutText(docReporter, 20)%></td>
      <td><%=CutText(docPlay, 20)%></td>
      <td><%=CutText(docSubmit, 20)%></td>
      <td>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank">编辑</a>
        <%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
        <a class="button is-small is-danger is-light" href="deldoc.asp?id=<%=rowId%>" onclick="return confirm('确定删除该稿件吗？');">删除</a>
        <%End If%>
      </td>
    </tr>
    <%
        iLoop = iLoop + 1
        rs.MoveNext
    Loop
    %>
    </tbody>
    </table>
    </div>
    <%
    ShowNavBar()
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
    %>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 那坡县融媒体中心</div></footer>
<script>
const jcDoc = () => {
  const ks = document.getElementById('docdataks').value;
  const js = document.getElementById('docdatajs').value;
  if ((ks !== '' || js !== '') && (ks === '' || js === '')) {
    alert('提交时间段的起止日期必须同时填写');
    return false;
  }
  return true;
};
</script>
</body>
</html>
<%
' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    base = "search.asp?sffy=shi&iPageNum="
    Response.Write "<nav class=""level is-mobile""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & base & "1"">首页</a><a class=""button is-small"" href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<span class=""button is-small"" disabled>首页</span><span class=""button is-small"" disabled>上一页</span>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<span class=""button is-small"" disabled>下一页</span><span class=""button is-small"" disabled>末页</span>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>
