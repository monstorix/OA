<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="sy.asp" -->
<%
' 注意：sy.asp 已声明 rssy/qx/sql/i/rs，config.asp 已声明 appPath/tmpPath/n，
' 本页（Option Explicit 生效）不得重复声明这些变量
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
%>
<%
' 权限模型：记者(jz)-编辑(bj)-管理员(admin) 三级
' ---------------- 分页与查询参数 ----------------
Dim iLoop, strSql, rsCount
Dim iPageNum, iRowsPerPage
Dim strWhere, totalRecords, totalPages
Dim rowId, docTitle, docSubmit, docPlay, docReporter
Dim docStatus, docType
Dim docTags, rsT
Dim tagMap, pageIds, firstId, curId, curHtml
Dim extraMap, extraCnt

If IsNumeric(Request.QueryString("iPageNum")) Then
    iPageNum = CLng(Request.QueryString("iPageNum"))
Else
    iPageNum = 1
End If
If iPageNum < 1 Then iPageNum = 1

iRowsPerPage = 30

' 按角色构建 WHERE：记者仅可见自己的稿件；编辑/管理员可见全部
strWhere = ""
If Session("jb") = "jz" Then
    ' Reporter 存用户ID（Int），按当前登录用户的ID过滤
    strWhere = " WHERE Reporter IN (" & QxToIn(Session("user_id")) & ")"
End If

' MySQL 原生分页：COUNT(*) 取总数，LIMIT 偏移,行数 定位当前页。
' 不再依赖 ADO 游标分页（PageSize/AbsolutePage 在 MySQL ODBC 下不可靠）
strSql = "SELECT COUNT(*) AS cnt FROM doc" & strWhere
Set rsCount = conn.Execute(strSql)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + iRowsPerPage - 1) \ iRowsPerPage
If totalPages < 1 Then totalPages = 1
If iPageNum > totalPages Then iPageNum = totalPages

' 当前最大稿件ID：作为前端新稿件轮询的基线（替代旧的定时整页刷新）
Dim newestDocId, rsNew
Set rsNew = conn.Execute("SELECT COALESCE(MAX(id), 0) AS maxId FROM doc")
newestDocId = CLng(rsNew("maxId"))
rsNew.Close
Set rsNew = Nothing

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示
' status+0 / type+0 显式转为整数返回：驱动可能把原始列按
' 布尔/位类型映射（True/False 或字节数组），客户端直接 CLng 会 Type Mismatch
strSql = "SELECT d.*, u.用户名 AS reporterName, d.status+0 AS statusNum, d.type+0 AS typeNum FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere & " ORDER BY d.id DESC LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open strSql, conn, 1, 1

' 标签一次性预取（消除逐行 N+1 查询）：先收集当页 doc_id（自增主键，无注入面），
' 再以一条 IN 查询取回全部关联标签，聚合为 Dictionary（doc_id → 已转义徽章 HTML），
' 行渲染时直接查内存。原实现每行发一次查询，一页 20 行即 20 次数据库往返。
Set tagMap = Server.CreateObject("Scripting.Dictionary")
' 合作记者预取容器：doc_id → 名单（、连接，已转义）与人数（绑定表除主记者外）
Set extraMap = Server.CreateObject("Scripting.Dictionary")
Set extraCnt = Server.CreateObject("Scripting.Dictionary")
If Not rs.EOF Then
    pageIds = ""
    firstId = True
    Do While Not rs.EOF
        If Not firstId Then pageIds = pageIds & ","
        pageIds = pageIds & CLng(rs("id"))
        firstId = False
        rs.MoveNext
    Loop
    Set rsT = conn.Execute("SELECT dt.doc_id, t.name, t.color FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    Do While Not rsT.EOF
        curId = CLng(rsT("doc_id"))
        curHtml = ""
        If tagMap.Exists(curId) Then curHtml = tagMap(curId)
        tagMap(curId) = curHtml & "<span class=""tag"" style=""background:" & TagColor(rsT("color") & "") & """>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
        rsT.MoveNext
    Loop
    rsT.Close
    Set rsT = Nothing
    ' 合作记者：绑定表中除主记者（doc.Reporter）外的其余绑定，一次 IN 查询取回
    ' （绑定表缺失时 ScoreReady 为 False，跳过——列表退化为仅显示主记者）
    If ScoreReady() Then
        Set rsT = conn.Execute("SELECT dr.doc_id, u.用户名 AS rname FROM doc_reporters dr" & _
                               " INNER JOIN oauser u ON u.id = dr.user_id" & _
                               " INNER JOIN doc d ON d.id = dr.doc_id" & _
                               " WHERE dr.doc_id IN (" & pageIds & ") AND dr.user_id <> d.Reporter" & _
                               " ORDER BY dr.doc_id, dr.user_id")
        Do While Not rsT.EOF
            curId = CLng(rsT("doc_id"))
            If extraMap.Exists(curId) Then
                extraMap(curId) = extraMap(curId) & "、" & Server.HTMLEncode(rsT("rname") & "")
                extraCnt(curId) = extraCnt(curId) + 1
            Else
                extraMap(curId) = Server.HTMLEncode(rsT("rname") & "")
                extraCnt(curId) = 1
            End If
            rsT.MoveNext
        Loop
        rsT.Close
        Set rsT = Nothing
    End If
    rs.MoveFirst
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "稿件库" %>
<!--#include file="pagehead.asp"-->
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
    <div class="level mb-2">
      <div class="level-left">
        <div class="level-item"><h1 class="title is-4 mb-0">稿件库</h1></div>
      </div>
      <div class="level-right">
        <div class="level-item">
              <a class="button is-link" href="DocEdit.asp"><span class="icon is-small"><i data-lucide="upload"></i></span><span>上传稿件</span></a>
            </div>
      </div>
    </div>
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
      <th>审稿状态</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    iLoop = 1
    Do While (Not rs.EOF) And (iLoop <= iRowsPerPage)
        ' 按列名读取（后续删除 DocID/lanmu 等停用列时不受列序影响）
        rowId      = rs("id")
        docTitle   = rs("DocTitle") & ""
        docSubmit  = rs("Docdata") & ""
        docPlay    = FormatPlayDate(rs("gjdata") & "")
        docReporter = rs("reporterName") & ""
        If docReporter = "" Then docReporter = "未知记者"
        ' 审稿状态：0=未审 1=通过 2=不通过（历史行 NULL 视为未审）
        docStatus = rs("statusNum") & ""
        If docStatus = "" Then
            docStatus = 0
        Else
            docStatus = CLng(docStatus)
        End If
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
      <td title="<%=Server.HTMLEncode(docTitle)%>"><%=CutText(docTitle, 20)%></td>
      <td><%If docType = 1 Then%><span class="tag is-warning is-light">新媒</span><%Else%><span class="tag is-info is-light">全平台</span><%End If%></td>
      <td><%
          ' 标签：来自页前一次性预取的 tagMap（见主查询后），行内无数据库查询；
          ' color 已在写入端白名单校验
          If tagMap.Exists(CLng(rowId)) Then Response.Write tagMap(CLng(rowId))
      %></td>
      <td><%=CutText(docReporter, 20)%><%
          ' 合作记者数字徽章：绑定表中除主记者外的额外记者数（悬停显示名单；
          ' users 图标与审稿状态 tag has-icon 同模式）
          If extraCnt.Exists(CLng(rowId)) Then
              Response.Write " <span class=""tag has-icon is-link is-light"" title=""合作记者：" & extraMap(CLng(rowId)) & """><i data-lucide=""users""></i>+" & extraCnt(CLng(rowId)) & "</span>"
          End If
      %></td>
      <td><%=CutText(docPlay, 20)%></td>
      <td><%=CutText(docSubmit, 20)%></td>
      <td><%
          ' 编辑/管理员：未审稿件显示 通过/不通过 快捷按钮，点击后该列变为状态显示
          ' 状态徽章统一 is-light + 勾/叉/钟图标：浅底降低整列色块噪音，图标保证一眼可辨
          If docStatus = 1 Then
              Response.Write "<span class=""tag has-icon is-success is-light""><i data-lucide=""check""></i>已通过</span>"
          ElseIf docStatus = 2 Then
              Response.Write "<span class=""tag has-icon is-danger is-light""><i data-lucide=""x""></i>未通过</span>"
          ElseIf Session("jb") = "admin" Or Session("jb") = "bj" Then
      %>
          <span class="review-actions">
              <a class="button is-small is-success" href="moddoc.asp?id=<%=rowId%>&amp;st=1"><span class="icon is-small"><i data-lucide="check"></i></span><span>通过</span></a>
              <a class="button is-small is-danger" href="moddoc.asp?id=<%=rowId%>&amp;st=2"><span class="icon is-small"><i data-lucide="x"></i></span><span>不通过</span></a>
          </span>
      <%
          Else
              Response.Write "<span class=""tag has-icon is-warning is-light""><i data-lucide=""clock""></i>未审</span>"
          End If
      %></td>
      <td>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
        <%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
        <a class="button is-small is-danger is-light" href="deldoc.asp?id=<%=rowId%>" onclick="return confirm('确定删除该稿件吗？');"><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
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

<%
' —— 越权软提醒：各操作页拦截后经 ?denied= 回跳至此，自动消隐弹框提示 ——
' 拦截来源：DocEdit(编辑读端)/moddoc(审稿)/delDoc(删除)/fix_doctype(管理区域)；
' savedoc 写端越权已自带显式错误页（可返回保留内容），不经此机制
Dim deniedMsg
Select Case Request.QueryString("denied") & ""
    Case "edit"   : deniedMsg = "无权限编辑该稿件：记者仅能编辑本人上稿或参与合作的稿件"
    Case "review" : deniedMsg = "无权限执行审稿操作：仅编辑与管理员可审稿"
    Case "del"    : deniedMsg = "无权限删除稿件：仅编辑与管理员可删除"
    Case "area"   : deniedMsg = "无权限访问该管理区域，已返回稿件库"
    Case Else     : deniedMsg = ""
End Select
%>
<%If deniedMsg <> "" Then%>
<div id="deniedToast" class="notification is-warning denied-toast" role="alert">
  <span class="icon is-medium mr-2" style="flex:none;"><i data-lucide="shield-alert"></i></span>
  <span><%=Server.HTMLEncode(deniedMsg)%></span>
</div>
<script>
// 自动消隐：停留 3.5 秒后淡出并移除（不阻断页面操作）
(() => {
  const t = document.getElementById('deniedToast');
  if (!t) { return; }
  setTimeout(() => {
    t.classList.add('denied-toast-out');
    setTimeout(() => { t.remove(); }, 500);
  }, 3500);
})();
</script>
<%End If%>

<!--#include file="pagefoot.asp"-->
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
<input type="hidden" id="newestDocId" value="<%=newestDocId%>">
<script>
// —— 新稿件提醒：轻量异步轮询 + 浏览器通知 ——
// 替代旧的定时整页刷新与提示音：每 60 秒 fetch 一次轻量接口
// （仅 MAX/COUNT 索引查询），有新稿件时经 Notification API 提醒，
// 通知未授权时降级为标题计数提示。记者不参与提醒。
let lastDocId = parseInt(document.getElementById('newestDocId').value, 10) || 0;
let newDocCount = 0;
const POLL_MS = 60000;

// 通知权限需用户手势授权：页面内首次点击时申请
if (window.Notification && Notification.permission === 'default') {
  const askOnce = () => {
    if (Notification.permission === 'default') { Notification.requestPermission(); }
    document.removeEventListener('click', askOnce);
  };
  document.addEventListener('click', askOnce);
}

const pollNewDocs = async () => {
  try {
    const res = await fetch(`newdoc_check.asp?since=${lastDocId}`);
    if (!res.ok) { return; }
    const d = await res.json();
    if (d.ok === false) {
      // 会话过期：停止轮询，顶部温和提示（新窗口重登，不打断当前浏览）
      clearInterval(pollTimer);
      if (!document.getElementById('sessExpiredBanner')) {
        const b = document.createElement('div');
        b.className = 'notification is-warning sess-banner';
        b.style.display = 'flex';
        b.innerHTML = '<span>登录状态已过期，新稿件提醒已暂停。</span>' +
          '<span class="sess-banner-actions"><a class="button is-small is-warning" href="login.asp" target="_blank">重新登录</a></span>';
        document.body.appendChild(b);
      }
      return;
    }
    if (d.maxId > lastDocId) { lastDocId = d.maxId; }
    if (d.cnt > 0) {
      newDocCount += d.cnt;
      document.title = `(${newDocCount}) 稿件库`;
      if (window.Notification && Notification.permission === 'granted') {
        const n = new Notification('新稿件提醒', { body: `有 ${d.cnt} 篇新稿件，点击查看`, tag: 'newdoc' });
        n.onclick = () => { window.focus(); window.location.reload(); };
      }
    }
  } catch (e) { /* 网络异常忽略，等待下一轮 */ }
};
const pollTimer = setInterval(pollNewDocs, POLL_MS);
</script>
<%End If%>
</body>
</html>
<%
' 截断文本并做 HTML 转义
Function CutText(s, n)
    s = CStr(s & "")
    If Len(s) > n Then
        CutText = Server.HTMLEncode(Left(s, n)) & "..."
    Else
        CutText = Server.HTMLEncode(s)
    End If
End Function

' 播出时间显示格式化：该列统一为 datetime 存储，历史数据时间部分恒为 0 点，
' 显示时剥离 0 点时间只留日期（yyyy-mm-dd，零填充）；非 0 点时间原样返回（防御性）
Function FormatPlayDate(ByVal s)
    Dim dt
    s = Trim(s & "")
    If Not IsDate(s) Then
        FormatPlayDate = s
        Exit Function
    End If
    dt = CDate(s)
    If Hour(dt) = 0 And Minute(dt) = 0 And Second(dt) = 0 Then
        FormatPlayDate = Year(dt) & "-" & Right("0" & Month(dt), 2) & "-" & Right("0" & Day(dt), 2)
    Else
        FormatPlayDate = s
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

' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    base = "gjgl.asp?iPageNum="
    Response.Write "<nav class=""level""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & base & "1"">首页</a><a class=""button is-small"" href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>
