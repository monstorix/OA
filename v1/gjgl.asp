<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="platcfg.asp"-->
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
Dim rowMap, rowOrder, rid, rowArr

If IsNumeric(Request.QueryString("iPageNum")) Then
    iPageNum = CLng(Request.QueryString("iPageNum"))
Else
    iPageNum = 1
End If
If iPageNum < 1 Then iPageNum = 1

iRowsPerPage = 30

' —— 排序（URL 参数 sort / dir，白名单）——
' 与 search.asp 同一套约定：「筛选」决定看哪些、「排序」决定先看哪个，语义正交；为免入口
' 繁复，只提供收敛的几项且**不做列头排序**——≤768px 表格会变卡片列表、表头隐藏，
' 列头排序在移动端不可用。本页无检索面板，排序条即结果区上方那一行。
' sort 为空＝默认记录号倒序；方向只认 asc/desc（其余归位 desc）；NULL 值恒排最后。
Dim sortKey, sortDir
sortKey = Trim(Request.QueryString("sort") & "")
sortDir = Trim(Request.QueryString("dir") & "")
If sortDir <> "asc" Then sortDir = "desc"
If sortKey <> "id" And sortKey <> "play" And sortKey <> "submit" And sortKey <> "reporter" Then sortKey = ""

' 按角色构建 WHERE：记者仅可见自己的稿件；编辑/管理员可见全部
strWhere = ""
If Session("jb") = "jz" Then
    ' Reporter 存用户ID（Int），按当前登录用户的ID过滤
    strWhere = " WHERE Reporter IN (" & QxToIn(Session("user_id")) & ")"
End If

' MySQL 原生分页：COUNT(*) 取总数，LIMIT 偏移,行数 定位当前页。
' 不再依赖 ADO 游标分页（PageSize/AbsolutePage 在 MySQL ODBC 下不可靠）
strSql = "SELECT COUNT(*) AS cnt FROM doc" & strWhere
' 【CONN_MODE Stage B2】漏迁补课：次级读取双路化（g3 优先/ADODB 回退）
Set rsCount = Nothing
If g3Ready Then Set rsCount = g3.Query(strSql)
If Not g3Ready Or IsEmpty(rsCount) Then Set rsCount = conn.Execute(strSql)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + iRowsPerPage - 1) \ iRowsPerPage
If totalPages < 1 Then totalPages = 1
If iPageNum > totalPages Then iPageNum = totalPages

' 当前最大稿件ID：作为前端新稿件轮询的基线（替代旧的定时整页刷新）
Dim newestDocId, rsNew
Set rsNew = Nothing
If g3Ready Then Set rsNew = g3.Query("SELECT COALESCE(MAX(id), 0) AS maxId FROM doc")
If Not g3Ready Or IsEmpty(rsNew) Then Set rsNew = conn.Execute("SELECT COALESCE(MAX(id), 0) AS maxId FROM doc")
newestDocId = CLng(rsNew("maxId"))
rsNew.Close
Set rsNew = Nothing

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示。
' 列表只取展示所需列、不再 SELECT d.*——DocContent/DocPlain 均为长文本，
' d.* 会把每行的正文双份整段传回 ASP（实测均值 ~4.9KB/行），一页 30 行
' 白白拖慢查询与渲染；编辑/预览均按 id 另页取数，列表侧无需正文。
' status+0 / type+0 显式转为整数返回：驱动可能把原始列按
' 布尔/位类型映射（True/False 或字节数组），客户端直接 CLng 会 Type Mismatch
' 【时区适配】DATETIME 列 SQL 端 DATE_FORMAT 字符串化：引擎配置非 UTC 时区时
' ADODB 会把 DATETIME 字面量按 UTC 解释、读出转为本地时间（+8h 偏移且跨日）；
' 字符串直达不经变体转换，VB 端 FmtDate 系对 ISO 字符串解析正确且无偏移
strSql = "SELECT d.id, d.DocTitle, DATE_FORMAT(d.Docdata, '%Y-%m-%d %H:%i:%s') AS Docdata, DATE_FORMAT(d.gjdata, '%Y-%m-%d %H:%i:%s') AS gjdata, d.status+0 AS statusNum, d.type+0 AS typeNum"
strSql = strSql & ", u.username AS reporterName"
strSql = strSql & " FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere
' 排序：白名单键 → ORDER BY；NULL 值恒排最后（(x IS NULL) 前置键），
' 同键再按记录号倒序——保证同名/NULL 行也有稳定顺序，翻页不漂移
If sortKey = "play" Then
    strSql = strSql & " ORDER BY (d.gjdata IS NULL) ASC, d.gjdata " & UCase(sortDir) & ", d.id DESC"
ElseIf sortKey = "submit" Then
    strSql = strSql & " ORDER BY (d.Docdata IS NULL) ASC, d.Docdata " & UCase(sortDir) & ", d.id DESC"
ElseIf sortKey = "reporter" Then
    strSql = strSql & " ORDER BY u.username " & UCase(sortDir) & ", d.id DESC"
ElseIf sortKey = "id" Then
    strSql = strSql & " ORDER BY d.id " & UCase(sortDir)
Else
    strSql = strSql & " ORDER BY d.id DESC"
End If
strSql = strSql & " LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
' 【G3DB 迁移】列表查询走 G3DB（g3conn.asp），不可用/失败回退 ADODB 旧路径。
' G3DB 结果集为 forward-only、MoveFirst 为静默无操作（2026-09-24 探针实证），
' 故两路统一废除「收集 pageIds 后 MoveFirst 回扫」——首遍即把行字段收进
' rowMap（doc_id → 字段数组），pageIds 保持插入顺序，渲染按序回放，
' 两条路径的收集与渲染代码完全一致
If g3Ready Then
    Set rs = g3.Query(strSql)
Else
    Set rs = Crt("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If
If IsEmpty(rs) Then
    Set rs = Crt("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If

' 标签一次性预取（消除逐行 N+1 查询）：先收集当页 doc_id（自增主键，无注入面），
' 再以一条 IN 查询取回全部关联标签，聚合为 Dictionary（doc_id → 已转义徽章 HTML），
' 行渲染时直接查内存。原实现每行发一次查询，一页 20 行即 20 次数据库往返。
Set rowMap = Crt("Scripting.Dictionary")
rowOrder = Array()
Set tagMap = Crt("Scripting.Dictionary")
' 合作记者预取容器：doc_id → 名单（、连接，已转义）与人数（绑定表除主记者外）
Set extraMap = Crt("Scripting.Dictionary")
Set extraCnt = Crt("Scripting.Dictionary")
If Not rs.EOF Then
    pageIds = ""
    firstId = True
    Do While Not rs.EOF
        If Not firstId Then pageIds = pageIds & ","
        pageIds = pageIds & CLng(rs("id"))
        firstId = False
        rowMap(CLng(rs("id"))) = Array(rs("id"), rs("DocTitle") & "", rs("Docdata") & "", rs("gjdata") & "", rs("reporterName") & "", rs("statusNum") & "", rs("typeNum") & "")
        rs.MoveNext
    Loop
    rowOrder = Split(pageIds, ",")
    ' 预取走 G3DB（g3conn.asp），查询失败回退 ADODB——预取失败时 tagMap/
    ' extraMap 留空，列表按既有降级语义仅显示主记者
    ' 徽章按分类区分：类型标签（kind=2，一稿一个）带图标 + tag-type 描边类，
    ' 专栏标签（kind=3，可多个）保留纯色底——kind 列未就绪时全部按专栏渲染
    Dim kindSql
    If TagKindReady() Then
        kindSql = "t.kind+0 AS kN"
    Else
        kindSql = "3 AS kN"
    End If
    Set rsT = Nothing
    If g3Ready Then Set rsT = g3.Query("SELECT dt.doc_id, t.name, t.color, " & kindSql & " FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    ' Not g3Ready 前置：g3Ready=False 时 rsT 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
    If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute("SELECT dt.doc_id, t.name, t.color, " & kindSql & " FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    Do While Not rsT.EOF
        curId = CLng(rsT("doc_id"))
        curHtml = ""
        If tagMap.Exists(curId) Then curHtml = tagMap(curId)
        If CLng("0" & (rsT("kN") & "")) = 2 Then
            curHtml = curHtml & "<span class=""tag has-icon tag-badge tag-type"" style=""background:" & TagColor(rsT("color") & "") & """ title=""类型标签""><i data-lucide=""tag""></i>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
        Else
            curHtml = curHtml & "<span class=""tag has-icon tag-badge tag-col"" style=""background:" & TagColor(rsT("color") & "") & """ title=""专栏标签""><i data-lucide=""hash""></i>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
        End If
        tagMap(curId) = curHtml
        rsT.MoveNext
    Loop
    rsT.Close
    Set rsT = Nothing
    ' 合作记者：绑定表中除主记者（doc.Reporter）外的其余绑定，一次 IN 查询取回
    ' （绑定表缺失时 ScoreReady 为 False，跳过——列表退化为仅显示主记者）
    If ScoreReady() Then
        Set rsT = Nothing
        If g3Ready Then Set rsT = g3.Query("SELECT dr.doc_id, u.username AS rname FROM doc_reporters dr" & _
                               " INNER JOIN oauser u ON u.id = dr.user_id" & _
                               " INNER JOIN doc d ON d.id = dr.doc_id" & _
                               " WHERE dr.doc_id IN (" & pageIds & ") AND dr.user_id <> d.Reporter" & _
                               " ORDER BY dr.doc_id, dr.user_id")
        If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute("SELECT dr.doc_id, u.username AS rname FROM doc_reporters dr" & _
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
End If
rs.Close
Set rs = Nothing

' 平台标签显示名/配色（site_settings，实现见 platcfg.asp）：列表「类型」列的平台
' 徽章与「标签」列的类型/专栏徽章同构渲染——此前硬编码 标准/新媒 + is-info/is-warning，
' 管理端改了平台名称/配色列表也不变（同一样式两套口径）。每页只取一次
Dim pltArr
pltArr = PlatCfg()

' 审播单模板选项（仅编辑/管理员；表可能尚未创建——OERN 兜底为空并回退默认模板，
' off 模式下绝不触 conn，保证稿件库本身不受影响）
Dim dfIds, dfNames, dfCnt
dfCnt = 0
ReDim dfIds(19)
ReDim dfNames(19)
If Session("jb") = "bj" Or Session("jb") = "admin" Then
    On Error Resume Next
    Err.Clear
    Set rsT = Nothing
    If g3Ready Then
        Set rsT = g3.Query("SELECT id, name FROM docform_tpl ORDER BY id LIMIT 20")
    End If
    If IsEmpty(rsT) Then
        If adodbMode <> "off" Then
            Set rsT = conn.Execute("SELECT id, name FROM docform_tpl ORDER BY id LIMIT 20")
        End If
    End If
    If Err.Number = 0 Then
        If Not IsEmpty(rsT) Then
            Do While Not rsT.EOF
                If dfCnt > 19 Then Exit Do
                dfIds(dfCnt) = CLng(rsT("id") & "")
                dfNames(dfCnt) = rsT("name") & ""
                dfCnt = dfCnt + 1
                rsT.MoveNext
            Loop
            rsT.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
End If

' 批量挂接候选标签（仅编辑/管理员；kind：2 类型 / 3 专栏，平台标签不参与挂接）。
' 与标签管理页语义一致：类型标签每稿 1 个（挂接即替换原有），专栏标签可多个。
' 上限 200 条避免超长下拉；kind 列未就绪时全部按专栏列出。
' 选项 HTML 在此拼装（含 optgroup 分组，空组不渲染），模板内只做一次输出
Dim tgIds, tgNames, tgKinds, tgCnt, tgOptHtml, tgI, tgPass, tgKn, tgBlock
tgCnt = 0
tgOptHtml = ""
ReDim tgIds(199)
ReDim tgNames(199)
ReDim tgKinds(199)
If Session("jb") = "bj" Or Session("jb") = "admin" Then
    Dim tgSql
    If TagKindReady() Then
        tgSql = "SELECT id, name, kind+0 AS kN FROM tags WHERE kind IN (2,3) ORDER BY kind, name LIMIT 200"
    Else
        tgSql = "SELECT id, name, 3 AS kN FROM tags ORDER BY name LIMIT 200"
    End If
    On Error Resume Next
    Err.Clear
    Set rsT = Nothing
    If g3Ready Then
        Set rsT = g3.Query(tgSql)
    End If
    If IsEmpty(rsT) Then
        If adodbMode <> "off" Then
            Set rsT = conn.Execute(tgSql)
        End If
    End If
    If Err.Number = 0 Then
        If Not IsEmpty(rsT) Then
            Do While Not rsT.EOF
                If tgCnt > 199 Then Exit Do
                tgIds(tgCnt) = CLng(rsT("id") & "")
                tgNames(tgCnt) = rsT("name") & ""
                tgKinds(tgCnt) = CLng("0" & (rsT("kN") & ""))
                If tgKinds(tgCnt) <> 2 Then tgKinds(tgCnt) = 3
                tgCnt = tgCnt + 1
                rsT.MoveNext
            Loop
            rsT.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
    ' 两趟分组输出（类型在前、专栏在后）；空组不产生 optgroup
    For tgPass = 0 To 1
        If tgPass = 0 Then
            tgKn = 2
        Else
            tgKn = 3
        End If
        tgBlock = ""
        For tgI = 0 To tgCnt - 1
            If tgKinds(tgI) = tgKn Then
                tgBlock = tgBlock & "<option value=""" & tgIds(tgI) & """ data-kind=""" & tgKn & """>" & Server.HTMLEncode(tgNames(tgI)) & "</option>"
            End If
        Next
        If tgBlock <> "" Then
            If tgKn = 2 Then
                tgOptHtml = tgOptHtml & "<optgroup label=""类型标签（每稿 1 个）"">" & tgBlock & "</optgroup>"
            Else
                tgOptHtml = tgOptHtml & "<optgroup label=""专栏标签（可多个）"">" & tgBlock & "</optgroup>"
            End If
        End If
    Next
End If

' 局部刷新模式（ajax=1 + 请求头 X-SR-Part: 1）：只输出结果区（#srResult），不输出外壳与尾部——
' 与 search.asp 同一套约定与同一前端模块（js/listlive.js）；条件/页码本就随 URL 往返，
' 故不需要第二套查询逻辑。额外要求请求头：防「地址栏手改 ajax=1 只拿到半截页」，
' 也让片段 URL 不可能经历史/书签复现
Dim ajaxReq
ajaxReq = (Trim(Request.QueryString("ajax") & "") = "1" And Trim(Request.ServerVariables("HTTP_X_SR_PART") & "") = "1")
%>
<% ' —— 外壳起点：局部刷新模式一律跳过（只留结果区 #srResult）—— %>
<%If Not ajaxReq Then%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "稿件库" %>
<!--#include file="pagehead.asp"-->

</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">稿件库</h1>
      <% ' 列表为空时中央空态框已有创建入口，右上角按钮隐藏避免重复 %>
      <% ' 批量工具条：**外壳内恒定渲染**——局部刷新只替换 #srResult、不会重渲染外壳，
           ' 若按 totalRecords 决定「是否渲染」，则「从空结果变成有结果」时工具条永不出现
           ' （用户实测：只有整页刷新后才可能看到）。故始终输出、空结果时带 is-hidden，
           ' 之后由 js/batchdl.js 在 listlive:updated 时按结果区是否有行同步显隐。 %>
      <div class="page-head-actions">
          <% ' 常态：批量下载（上传左侧）+ 上传稿件；批量模式（js/batchdl.js）下整组隐藏 %>
          <div class="buttons mb-0<%If totalRecords = 0 Then%> is-hidden<%End If%>" id="bdNormal">
            <button type="button" class="button" id="bdEnter" title="进入批量模式：勾选或按 ID 段选择稿件，可打包下载，也可生成审播单">
              <span class="icon is-small"><i data-lucide="layers"></i></span><span>批量操作</span>
            </button>
            <a class="button is-link" href="DocEdit.asp"><span class="icon is-small"><i data-lucide="upload"></i></span><span>上传稿件</span></a>
          </div>
          <% ' 批量模式工具条：确认/取消 + ID 段加入（默认隐藏，body.bd-mode 时显示） %>
          <% ' data-bd-store：跨页勾选的存储键（js/batchdl.js 按它把选择集存 sessionStorage，
             ' 翻页后自动恢复；退出批量模式即清空） %>
          <div class="buttons mb-0 is-hidden" id="bdBar" data-bd-store="gjgl">
            <span class="tag is-info is-light" id="bdCount">已选 0 篇</span>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">选择</span>
            <input class="input is-small bd-id-input" id="bdFrom" type="number" min="1" placeholder="起始ID" aria-label="起始记录号">
            <span class="has-text-grey is-size-7">–</span>
            <input class="input is-small bd-id-input" id="bdTo" type="number" min="1" placeholder="截止ID" aria-label="截止记录号">
            <button type="button" class="button is-small" id="bdRange" title="将记录号区间内的稿件加入选择（含未在当前页显示的记录）">加入ID段</button>
            </span>
            <% ' 分组分隔：选择控制 │ 稿件输出 │ 审播单输出 │ 退出 %>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">导出</span>
            <button type="button" class="button is-small is-link" id="bdGo" title="将选中稿件打包为 zip（每篇一个 doc）">
              <span class="icon is-small"><i data-lucide="download"></i></span><span>确认下载</span>
            </button>
            </span>
            <% ' 审播单：编辑/管理员专用（审签用表），模板可选，使用同一批选中稿件 %>
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">审播单</span>
            <span class="select is-small" title="审播单模板（在「模板与栏目管理」中调整）">
              <select id="bdFormTpl" aria-label="审播单模板">
<%If dfCnt = 0 Then%>
                <option value="0">默认模板</option>
<%
Else
    Dim dfI
    For dfI = 0 To dfCnt - 1
%>
                <option value="<%=dfIds(dfI)%>"><%=Server.HTMLEncode(dfNames(dfI))%></option>
<%
    Next
End If%>
              </select>
            </span>
            <% ' 非主要操作统一用默认（带外阴影）中性按钮：与串联单工具条同款——
               ' 仅「确认下载」为实心主操作；is-link is-light 会被 Bulma 的
               ' .button.is-link.is-light 覆盖为浅蓝无阴影，形成第三种观感，故弃用 %>
            <button type="button" class="button is-small" id="bdDocform" title="打开审播单打印视图：每页两篇（A5 对切），可直接打印或另存为 PDF">
              <span class="icon is-small"><i data-lucide="clipboard-check"></i></span><span>审播单打印/PDF</span>
            </button>
            </span>
            <% ' 批量挂接标签：候选按 kind 分组（类型每稿 1 个、挂接即替换原有；专栏可多个）；
               ' 全站尚无标签（或候选查询失败）时不渲染本组 %>
<%If tgCnt > 0 Then%>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">标签</span>
            <span class="select is-small" title="批量挂接标签：类型标签每稿仅 1 个（挂接即替换原有），专栏标签可多个（已挂接的自动跳过）">
              <select id="bdTagPick" aria-label="选择要挂接的标签">
                <option value="0">挂接标签…</option>
<%=tgOptHtml%>
              </select>
            </span>
            <button type="button" class="button is-small" id="bdTagGo" title="将选中稿件挂接为所选标签">
              <span class="icon is-small"><i data-lucide="tag"></i></span><span>挂接标签</span>
            </button>
            </span>
<%End If%>
<%End If%>
            <span class="bd-divider" aria-hidden="true"></span>
            <button type="button" class="button is-small" id="bdCancel">取消</button>
          </div>
      </div>
    </div>
<% ' —— 外壳终点：以下只余结果区，局部刷新（ajax=1）只回这一段 —— %>
<%End If%>

    <% ' 结果区容器：js/listlive.js 局部刷新时整块替换此节点（表格 + 分页条 / 空态卡）。
       ' data-live-* 即该模块的全部接线；本页无检索表单，故省略 data-live-form（只接翻页） %>
    <% ' data-live-batch-keep：选择集已持久化 → 批量模式下也走局部刷新（翻页不整页重绘） %>
    <div id="srResult" data-live-page="gjgl.asp" data-live-batch-keep="1">
    <%If totalRecords > 0 Then%>
    <% ' 排序条（结果区之上：与批量工具条/筛选分层，避免入口繁复） %>
    <%SortBar()%>
    <div class="table-container">
    <% ' is-card-list：≤768px 由 site.css §22.4 转为卡片式列表（隐藏标头，td 显示 data-label 字段名） %>
    <table class="table is-fullwidth is-striped is-hoverable is-narrow is-card-list">
    <thead>
    <tr>
      <% ' 批量下载选择列：默认隐藏，批量模式（body.bd-mode）下由 CSS 显示 %>
      <th class="bd-cell"></th>
      <th>记录号</th>
      <th>稿件标题</th>
      <th>平台</th>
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
    For Each rid In rowOrder
        ' 行字段来自首遍收集的 rowMap（两路一致），归一化逻辑与旧版逐行读取相同
        rowArr = rowMap(CLng(rid))
        rowId      = rowArr(0)
        docTitle   = rowArr(1)
        docSubmit  = FmtDateTime(rowArr(2))
        docPlay    = FormatPlayDate(rowArr(3) & "")
        docReporter = rowArr(4)
        If docReporter = "" Then docReporter = "未知记者"
        ' 审稿状态：0=未审 1=通过 2=不通过（历史行 NULL 视为未审）
        docStatus = rowArr(5)
        If docStatus = "" Then
            docStatus = 0
        Else
            docStatus = CLng(docStatus)
        End If
        ' 稿件类型：0=标准稿件 1=新媒（历史行 NULL 视为标准）
        docType = rowArr(6)
        If docType = "" Then
            docType = 0
        Else
            docType = CLng(docType)
        End If
        If docType <> 0 And docType <> 1 Then docType = 0
    %>
    <tr>
      <td class="bd-cell" data-label="选择"><input type="checkbox" class="bd-cb" value="<%=rowId%>" aria-label="选择稿件 <%=Server.HTMLEncode(CutText(docTitle, 20))%>"></td>
      <td class="td-nowrap" data-label="记录号"><%=rowId%></td>
      <td class="td-title" data-label="稿件标题" title="<%=Server.HTMLEncode(docTitle)%>"><%=CutText(docTitle, 20)%></td>
      <td class="td-tags" data-label="平台"><%
          ' 平台徽章（派生自 doc.type，不入 doc_tags）：与标签徽章同构，仅换分类图标
          ' （标准=tv / 新媒=smartphone），名称与底色取平台配置
          If docType = 1 Then
              Response.Write "<span class=""tag has-icon tag-badge tag-pf"" style=""background:" & TagColor(pltArr(3)) & """ title=""平台标签""><i data-lucide=""smartphone""></i>" & Server.HTMLEncode(pltArr(2) & "") & "</span>"
          Else
              Response.Write "<span class=""tag has-icon tag-badge tag-pf"" style=""background:" & TagColor(pltArr(1)) & """ title=""平台标签""><i data-lucide=""tv""></i>" & Server.HTMLEncode(pltArr(0) & "") & "</span>"
          End If
      %></td>
      <td class="td-tags" data-label="标签"><%
          ' 标签：来自页前一次性预取的 tagMap（见主查询后），行内无数据库查询；
          ' color 已在写入端白名单校验
          If tagMap.Exists(CLng(rowId)) Then Response.Write tagMap(CLng(rowId))
      %></td>
      <td data-label="记者"><%=CutText(docReporter, 20)%><%
          ' 合作记者数字徽章：绑定表中除主记者外的额外记者数（悬停显示名单；
          ' users 图标与审稿状态 tag has-icon 同模式）
          If extraCnt.Exists(CLng(rowId)) Then
              Response.Write " <span class=""tag has-icon is-link is-light"" title=""合作记者：" & extraMap(CLng(rowId)) & """><i data-lucide=""users""></i>+" & extraCnt(CLng(rowId)) & "</span>"
          End If
      %></td>
      <td class="td-nowrap" data-label="播出时间"><%=CutText(docPlay, 20)%></td>
      <td class="td-nowrap" data-label="提交时间"><%=CutText(docSubmit, 20)%></td>
      <td data-label="审稿状态"><%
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
      <td class="td-actions">
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
        <%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
        <% ' data-live-del：由 js/listlive.js 捕获接管为就地删除（确认后就地刷新，不离开列表页）；
           ' data-confirm/data-danger 保留——脚本不可用时由 js/ui.js 走原来的整页流程 %>
        <a class="button is-small is-danger is-light" data-live-del="1" href="deldoc.asp?id=<%=rowId%>" data-confirm="确定删除该稿件吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
        <%End If%>
      </td>
    </tr>
    <%
    Next
    %>
    </tbody>
    </table>
    </div>
    <%
    ShowNavBar()
    %>
    <%Else%>
    <div class="box has-text-centered py-5 mt-5">
      <span class="icon is-large has-text-warning"><i data-lucide="inbox"></i></span>
      <h2 class="title is-5 mt-3 mb-1"><%If Session("jb") = "jz" Then%>还没有属于您的稿件<%Else%>稿件库还没有稿件<%End If%></h2>
      <p class="help mb-0">点击下方按钮创建第一篇稿件。</p>
      <div class="buttons is-centered mt-4 mb-1">
        <a class="button is-link" href="DocEdit.asp"><span class="icon is-small"><i data-lucide="upload"></i></span><span>上传稿件</span></a>
      </div>
    </div>
    <%
    End If
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    %>
    </div>
<% ' —— 尾部（容器闭合 + 软提示 + 页脚脚本）也属外壳，局部刷新一律跳过 —— %>
<%If Not ajaxReq Then%>
  </div>
</section>

<%
' —— 越权软提醒：各操作页拦截后经 ?denied= 回跳至此，自动消隐弹框提示 ——
' 拦截来源：DocEdit(编辑读端)/moddoc(审稿)/delDoc(删除)/tags/admin_migrate 等管理区域；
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

<%End If%>

<!--#include file="pagefoot.asp"-->
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
<input type="hidden" id="newestDocId" value="<%=newestDocId%>">
<script src="js/gjgl.js?v=20260923-2"></script>
<%End If%>
<% ' 结果区局部刷新（翻页）：与搜索页共用同一实现，接线由 #srResult 的 data-live-* 声明 %>
<script src="js/listlive.js?v=20261029"></script>
<script src="js/batchdl.js?v=20261029"></script>
</body>
</html>
<%End If%>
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

' 排序参数后缀（放在 ? 之后、iPageNum 之前）：默认口径不写参数，URL 保持干净
Function SortSuffix()
    If sortKey = "" Then
        SortSuffix = ""
    Else
        SortSuffix = "sort=" & sortKey & "&dir=" & sortDir & "&"
    End If
End Function

' 排序链接目标串：默认口径（记录号倒序）回干净 URL，其余带 sort/dir
Function SortQs(ByVal k, ByVal d)
    If (k = "id" And d = "desc") Then
        SortQs = "gjgl.asp"
    Else
        SortQs = "gjgl.asp?sort=" & k & "&dir=" & d
    End If
End Function

' 结果区排序条：与 search.asp 同款（不做列头排序：≤768px 表格变卡片列表、表头隐藏）；
' 链接带 data-noload，由 js/listlive.js 接管为局部刷新，href 仍是完整 URL
Sub SortBar()
    ' mb-3：与搜索页排序条同口径（条与表格属同一组，取 12px）；上方间距由 .page-head 提供（12px）
    Response.Write "<div class=""level is-mobile mb-3""><div class=""level-left""><div class=""level-item""><span class=""is-size-7 has-text-grey mr-1"">排序</span></div><div class=""level-item""><div class=""buttons are-small"">"
    SortItem "id", "记录号"
    SortItem "play", "播出时间"
    SortItem "submit", "提交时间"
    SortItem "reporter", "记者"
    Response.Write "</div></div></div></div>"
End Sub

' 单个排序按钮：当前项高亮并带方向箭头，点击即反向（sort 为空即默认＝记录号倒序）
Sub SortItem(ByVal k, ByVal lbl)
    Dim cur, nd, cls, arrow
    cur = (sortKey = k) Or (k = "id" And sortKey = "")
    nd = sortDir
    arrow = ""
    If cur Then
        If sortDir = "asc" Then
            nd = "desc"
            arrow = " ↑"
        Else
            nd = "asc"
            arrow = " ↓"
        End If
    End If
    If cur Then
        cls = " is-link"
    Else
        cls = ""
    End If
    Response.Write "<a class=""button is-small" & cls & """ data-noload href=""" & SortQs(k, nd) & """"
    If cur Then Response.Write " title=""当前排序，点此反向"""
    Response.Write ">" & lbl & arrow & "</a>"
End Sub

' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    ' data-noload：分页链接由 js/listlive.js 接管为局部刷新（preventDefault 后 fetch），
    ' 导航不会真正发生——没这个标记的话 js/pageload.js 会弹出全屏遮罩且无人关闭
    base = "gjgl.asp?" & SortSuffix() & "iPageNum="
    Response.Write "<nav class=""level""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" data-noload href=""" & base & "1"">首页</a><a class=""button is-small"" data-noload href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" data-noload href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" data-noload href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>

