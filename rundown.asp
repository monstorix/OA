<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="idalloc.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown.asp — 播出串联单管理（列表 / 新建 / 删除 / 批量导出）
' 权限：编辑（bj）与管理员（admin）编排；记者无此区域。
' 【审核流已移除】原 0草稿→1待审→2已审 的流转与状态标签全部下线（文档流转
' 与审核由线下签单承担）；rundown.status 列保留但不再读写，新建固定写入 0，
' 便于日后如需恢复仍有字段可用。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

Dim act, rdFilter, rsL, rsN, msg, strSql
Dim rdDate, rdTitle, rdRemark, rdTplId, rdCol, newId, okW
Dim delId, txW, sortKey, sortDir, isAjaxDel, ajaxReq

' —— 播出日期筛选（rd）在**动作处理之前**解析 ——
' 列表页会被「写操作」的 GET/POST 再次命中（del/create…），这些请求必须带回当前查看
' 的日期，否则重定向后回到「今天」，管理历史档案时每次操作都被踢回本日（实测反馈）。
' 本块只做纯字符串处理（不触 DB），故可安全置于「结构未就绪」守卫之前
Dim rdTodayStr
rdFilter = DateNorm(Trim(Request.QueryString("rd") & ""), "date")
rdTodayStr = ""

' —— 排序 / 局部刷新 / 就地删除的请求级开关（同为纯字符串判断，可置于守卫之前）——
' 排序（sort / dir，白名单）：本页按「播出日期」浏览，排序只在当日这批单据内部有意义，
' 故键取「最近创建（默认，等价 id 倒序）·标题·栏目·条目数」——与 search/gjgl 同款约定：
' 筛选/定位决定看哪一批，排序决定批内先后；不做列头排序（窄屏表头会隐藏）
sortKey = Trim(Request.QueryString("sort") & "")
sortDir = Trim(Request.QueryString("dir") & "")
If sortDir <> "asc" Then sortDir = "desc"
If sortKey <> "title" And sortKey <> "colname" And sortKey <> "items" Then sortKey = ""

' 局部刷新模式（ajax=1 + 请求头 X-SR-Part: 1）：只回结果区（#srResult）
ajaxReq = (Trim(Request.QueryString("ajax") & "") = "1" And Trim(Request.ServerVariables("HTTP_X_SR_PART") & "") = "1")

' 就地删除（ajax=1 + 请求头 X-Live-Del: 1）：与 deldoc.asp 同款约定——
' 日期翻页/删除不再整页重载；失败一律回 {ok:false}，前端回退到原链接（即原有跳转流程）
isAjaxDel = (Trim(Request.QueryString("ajax") & "") = "1" _
    And Trim(Request.ServerVariables("HTTP_X_LIVE_DEL") & "") = "1")

Sub RdJson(ByVal okFlag, ByVal msg)
    Response.ContentType = "application/json"
    If okFlag Then
        Response.Write "{""ok"":true}"
    Else
        Response.Write "{""ok"":false,""msg"":""" & Replace(msg & "", """", "'") & """}"
    End If
End Sub

' 排序参数后缀（拼在 ? 之后）：默认口径不写参数，URL 保持干净；
' 日期翻页、删除回跳、日期控件表单都带上它，切日期/回跳后排序不丢
Function RdSortSuffix()
    If sortKey = "" Then
        RdSortSuffix = ""
    Else
        RdSortSuffix = "sort=" & sortKey & "&dir=" & sortDir & "&"
    End If
End Function

' 同上，但用于「已有查询串之后」的追加（跳转串、删除回跳）
Function RdBackSuffix()
    If sortKey = "" Then
        RdBackSuffix = ""
    Else
        RdBackSuffix = "&sort=" & sortKey & "&dir=" & sortDir
    End If
End Function

' 列表页跳转串：把当前查看日期一并带回（keepDate 空则不附加 rd）
Function RdListUrl(ByVal qs, ByVal keepDate)
    Dim u
    u = "rundown.asp"
    If qs <> "" Then u = u & "?" & qs
    If keepDate <> "" Then
        If InStr(u, "?") > 0 Then
            u = u & "&rd=" & Server.URLEncode(keepDate)
        Else
            u = u & "?rd=" & Server.URLEncode(keepDate)
        End If
    End If
    RdListUrl = u
End Function

' 日期串 ±N 天（输入输出均为 YYYY-MM-DD；非法输入返回空串）
Function RdShiftDay(ByVal dStr, ByVal dNum)
    Dim aD, dD
    RdShiftDay = ""
    If dStr = "" Then Exit Function
    aD = Split(dStr, "-")
    If UBound(aD) <> 2 Then Exit Function
    If Not IsNumeric(aD(0)) Then Exit Function
    If Not IsNumeric(aD(1)) Then Exit Function
    If Not IsNumeric(aD(2)) Then Exit Function
    dD = DateSerial(CLng(aD(0)), CLng(aD(1)), CLng(aD(2)) + dNum)
    RdShiftDay = Year(dD) & "-" & Right("0" & Month(dD), 2) & "-" & Right("0" & Day(dD), 2)
End Function

' 排序链接目标串：默认口径（最近创建）回干净 URL，其余带 sort/dir。
' rd 必须带上——否则点排序会跳到今天；调用点在渲染期（rdShow 已赋值）
Function RdSortQs(ByVal k, ByVal d)
    Dim u
    u = "rundown.asp?rd=" & Server.URLEncode(rdShow)
    If Not (k = "id" And d = "desc") Then
        u = u & "&sort=" & k & "&dir=" & d
    End If
    RdSortQs = u
End Function

' 结果区排序条：与 search/gjgl 同款（不做列头排序——窄屏表头会隐藏）。本页按「播出日期」
' 浏览，排序只在当日这批单据内部有意义，故键取 最近创建（默认）/标题/栏目/条目数
Sub SortBar()
    Response.Write "<div class=""level is-mobile mb-3""><div class=""level-left""><div class=""level-item""><span class=""is-size-7 has-text-grey mr-1"">排序</span></div><div class=""level-item""><div class=""buttons are-small"">"
    SortItem "id", "最近创建"
    SortItem "title", "标题"
    SortItem "colname", "栏目"
    SortItem "items", "条目数"
    Response.Write "</div></div></div></div>"
End Sub

' 单个排序按钮：当前项高亮并带方向箭头，点击即反向（sort 为空即默认＝最近创建/记录号倒序）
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
    Response.Write "<a class=""button is-small" & cls & """ data-noload href=""" & RdSortQs(k, nd) & """"
    If cur Then Response.Write " title=""当前排序，点此反向"""
    Response.Write ">" & lbl & arrow & "</a>"
End Sub

' —— 结构未就绪提示（并发首触 DDL 丢失时自愈重试，不 500）——
If Not RnReady() Then
    RnRelease
    pageTitle = "播出串联单"
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="notification is-warning">播出串联单数据表尚未初始化成功（可能为并发首次访问所致），刷新本页将自动重试；若持续出现请联系管理员。
<%If Session("RundownErr") & "" <> "" Then%>（原因：<%=RnHTM(Session("RundownErr"))%>）<%End If%></div>
  </div>
</section>
<!--#include file="pagefoot.asp"-->
</body>
</html>
<%
    Response.End
End If

' 「今天」基准与全站既有口径一致（DB 侧 CURDATE，避免应用/DB 时区不一致时错位）；
' 需 DB 就绪，故置于守卫之后
Set rsL = RnQ("SELECT DATE_FORMAT(CURDATE(), '%Y-%m-%d') AS todayS")
rdTodayStr = rsL("todayS") & ""
rsL.Close
Set rsL = Nothing
If rdTodayStr = "" Then
    rdTodayStr = Year(Date()) & "-" & Right("0" & Month(Date()), 2) & "-" & Right("0" & Day(Date()), 2)
End If

' ================= 动作处理（渲染前完成，出口均释放资源）=================
act = Request.QueryString("act") & ""

' —— 新建（POST）——
If act = "create" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    rdDate = DateNorm(Trim(Request.Form("rdate") & ""), "date")
    rdTitle = Trim(Request.Form("title") & "")
    rdRemark = Trim(Request.Form("remark") & "")
    ' 整单栏目（条目留空即继承；模板可配默认栏目并在新建时预填）
    rdCol = Trim(Request.Form("colname") & "")
    If Len(rdCol) > 50 Then rdCol = Left(rdCol, 50)
    rdTplId = RnValLng(Request.Form("tpl_id"))
    If rdTplId < 0 Then rdTplId = 0
    If rdDate = "" Or rdTitle = "" Then
        ' 回执仍停在用户当时查看的日期（rdDate 优先，回退请求携带的 rd）
        If rdDate = "" Then rdDate = rdFilter
        RnRelease
        Response.Redirect RdListUrl("msg=badinput", rdDate)
        Response.End
    End If
    ' 显式分配最小可用 ID（AUTO_INCREMENT 表接受显式主键；避免插入后
    ' 回查 MAX(id) 在并发新建时错挂他人单据）。
    ' 【CONN_MODE off】兜底分配不得触 conn（stub 即 Err 5）——改经 RnQ
    ' （g3 优先，ADODB 仅 eager/lazy 兜底），并整体 OERN 包裹防 500
    If g3Ready Then
        newId = NextFreeIdG3(g3, "rundown", "", "")
    End If
    If newId <= 0 Then
        On Error Resume Next
        Err.Clear
        Set rsN = RnQ("SELECT COALESCE(MAX(id), 0) + 1 AS freeId FROM rundown")
        If Err.Number = 0 Then
            If Not rsN.EOF Then newId = RnValLng(rsN("freeId"))
            rsN.Close
            Set rsN = Nothing
        End If
        Err.Clear
        On Error GoTo 0
    End If
    If newId <= 0 Then
        RnRelease
        Response.Redirect RdListUrl("msg=fail", rdDate)
        Response.End
    End If
    strSql = "INSERT INTO rundown (id, rdate, title, tpl_id, status, creator_id, creator_name, create_time, remark, colname) VALUES ("
    strSql = strSql & newId & ", '" & RnSqlStr(rdDate) & "', '" & RnSqlStr(rdTitle) & "', " & rdTplId
    strSql = strSql & ", 0, " & RnValLng(Session("user_id")) & ", '" & RnSqlStr(Session("user") & "") & "', NOW(), '" & RnSqlStr(rdRemark)
    strSql = strSql & "', '" & RnSqlStr(rdCol) & "')"
    okW = RnWrite(strSql)
    RnRelease
    If okW Then
        Response.Redirect "rundown_edit.asp?id=" & newId
    Else
        Response.Redirect RdListUrl("msg=fail", rdDate)
    End If
    Response.End
End If

' —— 删除（级联清理条目；g3 事务，回退顺序删除）——
If act = "del" Then
    delId = RnValLng(Request.QueryString("id"))
    If delId > 0 Then
        okW = False
        If g3Ready Then
            On Error Resume Next
            Err.Clear
            Set txW = g3.Begin()
            If Not IsEmpty(txW) Then
                txW.Exec "DELETE FROM rundown_item WHERE rundown_id=?", delId
                If Err.Number = 0 Then
                    txW.Exec "DELETE FROM rundown WHERE id=?", delId
                End If
                If Err.Number = 0 Then
                    txW.Commit
                    okW = True
                Else
                    Err.Clear
                    txW.Rollback
                End If
            End If
            Err.Clear
            On Error GoTo 0
        End If
        If Not okW And adodbMode <> "off" Then
            ' 兜底删除：仅 ADODB 可用模式（off 下 stub 必抛 Err 5，跳过）；
            ' OERN 包裹吸收异常，避免响亮 500（g3 可用时不会走到本支）
            On Error Resume Next
            Err.Clear
            EnsureConn
            conn.Execute "DELETE FROM rundown_item WHERE rundown_id=" & delId
            If Err.Number = 0 Then
                conn.Execute "DELETE FROM rundown WHERE id=" & delId
                If Err.Number = 0 Then okW = True
            End If
            Err.Clear
            On Error GoTo 0
        End If
    End If
    RnRelease
    ' 就地删除出口（列表页确认后调用）：资源已释放，只回结果，由前端就地刷新列表；
    ' 失败同样回 JSON，前端据此回退到原链接（即下面这套正常跳转流程）
    If isAjaxDel Then
        If delId <= 0 Then
            RdJson False, "未指定要删除的串联单"
        ElseIf okW Then
            RdJson True, ""
        Else
            RdJson False, "删除失败，请重试"
        End If
        Response.End
    End If
    ' 删除后仍停在当前查看的日期（rd 由删除链接带回；缺省则回今天）
    Response.Redirect RdListUrl("msg=deleted" & RdBackSuffix(), rdFilter)
    Response.End
End If

' ================= 列表渲染 =================
msg = Request.QueryString("msg") & ""

' 默认模板选项（新建与批量导出共用；defcol = 模板默认栏目，新建时预填）
Dim tplIds, tplNames, tplScopes, tplDefcols, tplCnt, ti
tplCnt = 0
ReDim tplIds(19)
ReDim tplNames(19)
ReDim tplScopes(19)
ReDim tplDefcols(19)
Set rsL = RnQ("SELECT id, name, scope+0 AS scopeNum, defcol FROM rundown_tpl ORDER BY id")
Do While Not rsL.EOF
    If tplCnt > 19 Then Exit Do
    tplIds(tplCnt) = CLng(rsL("id") & "")
    tplNames(tplCnt) = rsL("name") & ""
    tplScopes(tplCnt) = CLng(rsL("scopeNum") & "")
    tplDefcols(tplCnt) = rsL("defcol") & ""
    tplCnt = tplCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' 模板下拉选项（两处复用，文案由调用方给）：
'   按选择 → 「导出模板」：套用所选模板排版（覆盖各单自身模板）
'   按日期段 → 「模板」：作为多条件筛选之一（只导出用该模板建的串联单）
' firstLabel 为「不指定 / 全部」项文案（值恒为 0）
Sub RdTplOpts(ByVal firstLabel)
    Dim oi
    Response.Write "<option value=""0"">" & RnHTM(firstLabel) & "</option>"
    If tplCnt > 0 Then
        For oi = 0 To tplCnt - 1
            Response.Write "<option value=""" & tplIds(oi) & """>" & RnHTM(tplNames(oi)) & "（" & RnScopeName(tplScopes(oi)) & "）</option>"
        Next
    End If
End Sub

' 当日（或筛选日）串联单列表（条目数子查询，单行聚合避免 N+1）
Dim listIds, listDates, listTitles, listCreator, listCreated, listTplName, listCnt2, listCnt, listCols
listCnt = 0
ReDim listIds(99)
ReDim listDates(99)
ReDim listTitles(99)
ReDim listCreator(99)
ReDim listCreated(99)
ReDim listTplName(99)
ReDim listCnt2(99)
ReDim listCols(99)
strSql = "SELECT r.id, DATE_FORMAT(r.rdate, '%Y-%m-%d') AS rdateS, r.title, r.creator_name, r.colname"
strSql = strSql & ", DATE_FORMAT(r.create_time, '%Y-%m-%d %H:%i') AS createdS, t.name AS tplName"
strSql = strSql & ", (SELECT COUNT(*) FROM rundown_item ri WHERE ri.rundown_id = r.id) AS itemCnt"
strSql = strSql & " FROM rundown r LEFT JOIN rundown_tpl t ON t.id = r.tpl_id"
If rdFilter <> "" Then
    strSql = strSql & " WHERE r.rdate = '" & RnSqlStr(rdFilter) & "'"
Else
    strSql = strSql & " WHERE r.rdate = CURDATE()"
End If
' 排序：白名单键 → ORDER BY（批内排序）。NULL 值恒排最后，同键再按 id 倒序，
' 保证同名/NULL 行次序确定；itemCnt 是选择列表里的条目数子查询别名
If sortKey = "title" Then
    strSql = strSql & " ORDER BY (r.title IS NULL) ASC, r.title " & UCase(sortDir) & ", r.id DESC LIMIT 100"
ElseIf sortKey = "colname" Then
    strSql = strSql & " ORDER BY (r.colname IS NULL) ASC, r.colname " & UCase(sortDir) & ", r.id DESC LIMIT 100"
ElseIf sortKey = "items" Then
    strSql = strSql & " ORDER BY itemCnt " & UCase(sortDir) & ", r.id DESC LIMIT 100"
Else
    strSql = strSql & " ORDER BY r.id DESC LIMIT 100"
End If
Set rsL = RnQ(strSql)
Do While Not rsL.EOF
    If listCnt > 99 Then Exit Do
    listIds(listCnt) = CLng(rsL("id") & "")
    listDates(listCnt) = rsL("rdateS") & ""
    listTitles(listCnt) = rsL("title") & ""
    listCreator(listCnt) = rsL("creator_name") & ""
    listCreated(listCnt) = rsL("createdS") & ""
    listTplName(listCnt) = rsL("tplName") & ""
    listCnt2(listCnt) = CLng(rsL("itemCnt") & "")
    listCols(listCnt) = rsL("colname") & ""
    listCnt = listCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' 栏目字典（新建弹窗 datalist 建议；保存条目时新栏目自动收录）
Dim colCsv, colPairsC, cpiC
colCsv = RnColNamesCsv()

' 筛选输入框显示值：未带筛选参数时默认当天（DB 侧 CURDATE 口径）
Dim rdShow
rdShow = rdFilter
If rdShow = "" Then
    rdShow = rdTodayStr
End If

' 日期翻页（逐日浏览历史档案）：相邻两日由显示值推算，串非法时按钮自动隐藏
Dim rdPrev, rdNext
rdPrev = RdShiftDay(rdShow, -1)
rdNext = RdShiftDay(rdShow, 1)

RnRelease
%>
<% ' —— 外壳起点：局部刷新模式一律跳过（只留结果区 #srResult）—— %>
<%If Not ajaxReq Then%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "播出串联单" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/rundown.css?v=20261016">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">播出串联单</h1>
      <% ' 日期翻页：逐日浏览历史档案（与日期控件同为「查看某日」入口，故同放标头右侧） %>
      <div class="page-head-actions">
          <% ' data-noload：翻页链接由 js/listlive.js 接管为局部刷新（preventDefault 后 fetch），
             ' 导航不真正发生——没这个标记的话 js/pageload.js 会弹全屏遮罩且无人关闭；
             ' 排序后缀随行，切日期后排序不丢 %>
          <div class="buttons mb-0">
            <a class="button is-small" data-live-mirror="rdPrev" data-noload href="rundown.asp?rd=<%=Server.URLEncode(rdPrev)%><%=RdBackSuffix()%>" title="查看前一日（逐日浏览历史档案）">
              <span class="icon is-small"><i data-lucide="chevron-left"></i></span><span>前一日</span>
            </a>
            <a class="button is-small<%If rdShow = rdTodayStr Then%> is-static<%End If%>" data-live-mirror="rdToday" data-live-mirror-class="is-static" data-noload href="rundown.asp?rd=<%=Server.URLEncode(rdTodayStr)%><%=RdBackSuffix()%>" title="回到今天">今天</a>
            <a class="button is-small" data-live-mirror="rdNext" data-noload href="rundown.asp?rd=<%=Server.URLEncode(rdNext)%><%=RdBackSuffix()%>" title="查看后一日">
              <span>后一日</span><span class="icon is-small"><i data-lucide="chevron-right"></i></span>
            </a>
          </div>
          <% ' 日期控件与「查看当日」按钮同为 is-small：与左侧翻页按钮同尺寸，避免大小混排。
             ' id 供 js/listlive.js 接管（切日期走局部刷新）；排序随隐藏域带回 %>
          <form id="rdDayForm" method="get" action="rundown.asp" class="rd-daypick field has-addons mb-0">
            <input type="hidden" name="sort" value="<%=RnHTM(sortKey)%>">
            <input type="hidden" name="dir" value="<%=RnHTM(sortDir)%>">
            <div class="control">
              <input class="input is-small" type="date" name="rd" value="<%=RnHTM(rdShow)%>" aria-label="播出日期">
            </div>
            <div class="control">
              <button type="submit" class="button is-small is-link"><span class="icon is-small"><i data-lucide="calendar-search"></i></span><span>查看当日</span></button>
            </div>
          </form>
      </div>
    </div>
<%If msg = "badinput" Then%>
    <div class="notification is-danger is-light py-2">日期与标题均为必填，请重新填写。</div>
<%ElseIf msg = "fail" Then%>
    <div class="notification is-danger is-light py-2">保存失败，请重试。</div>
<%ElseIf msg = "deleted" Then%>
    <div class="notification is-info is-light py-2">串联单已删除。</div>
<%End If%>

    <% ' 新建入口 + 模板管理入口 + 日期段批量入口（后两者走弹窗，不占版面） %>
    <div class="buttons mb-3" id="rdNormal">
      <button type="button" class="button is-link" id="rdCreateBtn">
        <span class="icon is-small"><i data-lucide="plus"></i></span><span>新建串联单</span>
      </button>
      <button type="button" class="button is-light" id="rdBatchBtn">
        <span class="icon is-small"><i data-lucide="download"></i></span><span>批量导出</span>
      </button>
      <a class="button is-light" href="rundown_tpl.asp">
        <span class="icon is-small"><i data-lucide="table-properties"></i></span><span>模板与栏目管理</span>
      </a>
    </div>
    <% ' 批量导出模式工具条（js/rundown.js 切换显示）：来源二选一——
       ' 按选择=勾选行导出（≤30 份）；按日期段=跨日+栏目（≤50 份）；
       ' 两种来源均支持 打包 zip / 合并单文件 doc；选择列随批量模式显隐 %>
    <div class="box py-2 mb-3 is-hidden" id="rdBar">
      <% ' 主行：已选计数 · 来源切换 · 操作按钮 —— 高度恒定（条件随来源在参数行整组切换） %>
      <div class="rd-bar-main">
        <span class="tag is-info is-light" id="rdCount">已选 0 份</span>
        <label class="radio is-size-7"><input type="radio" name="rdMode" value="sel" id="rdModeSel" checked>按选择</label>
        <label class="radio is-size-7"><input type="radio" name="rdMode" value="range" id="rdModeRange">按日期段</label>
        <% ' 输出格式：表格 doc（打印表格）/ txt 纯文本（模板「纯文本导出」令牌合成）。
           ' 与来源正交，故置于主行；选 txt 时另显「合并为 Word（纯文本）」按钮 %>
        <span class="rd-field">
          <label class="is-size-7 has-text-grey" for="rdFmt">格式</label>
          <span class="select is-small">
            <select id="rdFmt" aria-label="输出格式" title="表格 doc＝打印表格；txt 纯文本＝按模板「纯文本导出」的开头行/条目行令牌合成">
              <option value="doc">表格 doc</option>
              <option value="txt">纯文本 txt</option>
            </select>
          </span>
        </span>
        <button type="button" class="button is-small is-link" id="rdZip"><span class="icon is-small"><i data-lucide="download"></i></span><span>打包下载</span></button>
        <button type="button" class="button is-small" id="rdMerge"><span class="icon is-small"><i data-lucide="files"></i></span><span>合并为单文件</span></button>
        <% ' 仅 txt 模式显示：把各单纯文本按序拼成一份 Word（纯文本排版，分页保留） %>
        <button type="button" class="button is-small is-hidden" id="rdZipWord"><span class="icon is-small"><i data-lucide="file-text"></i></span><span>合并为 Word（纯文本）</span></button>
        <button type="button" class="button is-small" id="rdExit"><span class="icon is-small"><i data-lucide="x"></i></span><span>退出批量</span></button>
      </div>
      <% ' 参数行：**每个来源自带完整条件组（含模板）**，行高固定——切换来源时布局不跳动。
         ' 模板在两处语义不同：按选择＝套用模板排版（覆盖）；按日期段＝多条件筛选之一。
         ' 原先把模板放在主行「共用」，切换后既像按选择专属、又在日期段模式下无筛选作用（实测反馈） %>
      <div class="rd-src-row">
        <div class="rd-src-pane" id="rdPaneSel">
          <% ' 标签与控件包成 .rd-field：组内紧贴(.35rem)、组间留 1rem——
             ' 原先子项等距 .5rem 且标签被强制 4rem 宽，导致「模板」标签看起来贴在前一个下拉上 %>
          <span class="rd-field">
            <label class="is-size-7 has-text-grey" for="rdTplSel">导出模板</label>
            <span class="select is-small">
              <select id="rdTplSel" aria-label="导出模板" title="按选择导出所用模板：默认各单用自身模板，也可统一套用某个模板排版">
                <%RdTplOpts "按各单自身模板"%>
              </select>
            </span>
          </span>
          <span class="is-size-7 has-text-grey">勾选下方列表行后打包，一次最多 30 份。</span>
        </div>
        <div class="rd-src-pane is-hidden" id="rdPaneRange">
          <span class="rd-field">
            <input class="input is-small rd-date" type="date" data-live-mirror="rxFrom" id="rxFrom" value="<%=RnHTM(rdShow)%>" aria-label="开始日期">
            <span class="rd-sep">–</span>
            <input class="input is-small rd-date" type="date" data-live-mirror="rxTo" id="rxTo" value="<%=RnHTM(rdShow)%>" aria-label="结束日期">
          </span>
          <span class="rd-field">
            <label class="is-size-7 has-text-grey" for="rxCol">栏目</label>
            <span class="select is-small">
              <select id="rxCol" aria-label="栏目筛选">
                <option value="">全部栏目</option>
<%
Dim rxPairs, rxi
If colCsv <> "" Then
    rxPairs = Split(colCsv, ",")
    For rxi = 0 To UBound(rxPairs)
%>
                <option value="<%=RnHTM(rxPairs(rxi))%>"><%=RnHTM(rxPairs(rxi))%></option>
<%
    Next
End If
%>
              </select>
            </span>
          </span>
          <span class="rd-field">
            <label class="is-size-7 has-text-grey" for="rxTpl">模板</label>
            <span class="select is-small">
              <select id="rxTpl" aria-label="模板筛选" title="多条件筛选之一：选择具体模板＝只导出用该模板建的串联单（日期段 ∧ 栏目 ∧ 模板）">
                <%RdTplOpts "全部模板"%>
              </select>
            </span>
          </span>
          <span class="rd-field">
            <label class="is-size-7 has-text-grey" for="rxBlank">空白补记行</label>
            <input class="input is-small rd-num" type="number" id="rxBlank" min="0" max="20" value="8" aria-label="空白补记行数" title="空白补记行数（0–20）">
          </span>
          <span class="is-size-7 has-text-grey">一次最多 50 份</span>
        </div>
      </div>
    </div>
<% ' —— 外壳终点：以下只余结果区，局部刷新（ajax=1）只回这一段 —— %>
<%End If%>

    <% ' 结果区容器：js/listlive.js 局部刷新时整块替换此节点。
       ' data-live-form：日期控件表单（切日期走局部刷新）；data-live-row：行元素选择器——
       ' 就地删除后就地刷新时判断是否已空（空则整页刷新，右上角批量入口需随之收隐） %>
    <div id="srResult" data-live-page="rundown.asp" data-live-form="rdDayForm" data-live-sync="rd,sort,dir" data-live-row=".rd-sel">
    <% ' 外壳镜像源（**必需**）：外壳里的翻页链接/日期默认值不会被片段替换，会一直指向
       ' 「上一次整页加载」的参数（症状：切过一次后再点原地不动）。故在片段内放一份隐藏的
       ' 权威值，由 js/listlive.js 拷回外壳标了 data-live-mirror="同名键" 的元素。
       ' 用内联 display:none 而非 hidden 属性：Bulma 1 的层叠可能让 UA 的 [hidden] 失效 %>
    <span style="display:none">
      <a data-live-src="rdPrev" href="rundown.asp?rd=<%=Server.URLEncode(rdPrev)%><%=RdBackSuffix()%>"></a>
      <a data-live-src="rdToday"<%If rdShow = rdTodayStr Then%> class="is-static"<%End If%> href="rundown.asp?rd=<%=Server.URLEncode(rdTodayStr)%><%=RdBackSuffix()%>"></a>
      <a data-live-src="rdNext" href="rundown.asp?rd=<%=Server.URLEncode(rdNext)%><%=RdBackSuffix()%>"></a>
      <input type="hidden" data-live-src="rxFrom" value="<%=RnHTM(rdShow)%>">
      <input type="hidden" data-live-src="rxTo" value="<%=RnHTM(rdShow)%>">
      <input type="hidden" data-live-src="rdate" value="<%=RnHTM(rdShow)%>">
    </span>
<%If listCnt = 0 Then%>
    <div class="box has-text-centered py-5 mt-5">
      <span class="icon is-large has-text-warning"><i data-lucide="clapperboard"></i></span>
      <h2 class="title is-5 mt-3 mb-1">该日期还没有串联单</h2>
      <p class="help mb-0">点上方「新建串联单」创建当日编排。</p>
    </div>
<%Else%>
    <% ' 排序条（结果区之上：与日期翻页/批量工具条分层） %>
    <%SortBar()%>
    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
    <thead>
    <tr>
      <th class="rd-sel-cell"></th>
      <th>日期</th>
      <th>标题</th>
      <th>栏目</th>
      <th>模板</th>
      <th>条目</th>
      <th>创建人</th>
      <th>创建时间</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
<%
Dim li
For li = 0 To listCnt - 1
%>
    <tr>
      <td class="rd-sel-cell"><input type="checkbox" class="rd-sel" value="<%=listIds(li)%>" aria-label="选择 <%=RnHTM(listTitles(li))%>"></td>
      <td class="td-nowrap"><%=RnHTM(listDates(li))%></td>
      <td class="td-title" title="<%=RnHTM(listTitles(li))%>"><%=RnHTM(listTitles(li))%></td>
      <td><%If listCols(li) = "" Then%><span class="has-text-grey">—</span><%Else%><%=RnHTM(listCols(li))%><%End If%></td>
      <td><%=RnHTM(listTplName(li))%><%If listTplName(li) = "" Then%><span class="has-text-grey">未指定</span><%End If%></td>
      <td><%=listCnt2(li)%></td>
      <td><%=RnHTM(listCreator(li))%></td>
      <td class="td-nowrap"><%=RnHTM(listCreated(li))%></td>
      <td class="td-actions">
        <a class="button is-small is-link is-light" href="rundown_edit.asp?id=<%=listIds(li)%>"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编排</span></a>
        <a class="button is-small is-light" href="rundown_print.asp?id=<%=listIds(li)%>" target="_blank" title="打印、下载 doc 与纯文本导出"><span class="icon is-small"><i data-lucide="printer"></i></span><span>打印 / 导出</span></a>
        <% ' 删除链接带回当前查看日期：否则重定向回「今天」，管理历史档案时被踢回本日 %>
        <% ' data-live-del：由 js/listlive.js 捕获接管为就地删除（确认后就地刷新，不离开列表页）；
           ' data-confirm/data-danger 保留——脚本不可用时由 js/ui.js 走原来的整页流程 %>
        <a class="button is-small is-danger is-light" data-live-del="1" href="rundown.asp?act=del&amp;id=<%=listIds(li)%>&amp;rd=<%=Server.URLEncode(rdShow)%><%=Replace(RdBackSuffix(), "&", "&amp;")%>" data-confirm="确定删除该串联单及其全部条目吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
      </td>
    </tr>
<%
Next
%>
    </tbody>
    </table>
    </div>
<%End If%>
    </div>
<% ' —— 尾部（容器闭合 + 弹窗 + 页脚脚本）也属外壳，局部刷新一律跳过 —— %>
<%If Not ajaxReq Then%>
  </div>
</section>

    <% ' 新建串联单弹窗（js/rundown.js 唤起；Esc/遮罩/× 关闭） %>
    <div class="modal" id="createModal">
      <div class="modal-background" data-close-create></div>
      <div class="modal-card ui-modal-sm">
        <header class="modal-card-head">
          <p class="modal-card-title">新建串联单</p>
          <button type="button" class="delete" aria-label="关闭" data-close-create></button>
        </header>
        <form method="post" action="rundown.asp?act=create">
          <section class="modal-card-body">
            <div class="field">
              <label class="label is-small mb-0">播出日期</label>
              <div class="control"><input class="input" type="date" name="rdate" data-live-mirror="rdate" value="<%=RnHTM(rdShow)%>" required></div>
            </div>
            <div class="field">
              <label class="label is-small mb-0">标题</label>
              <div class="control"><input class="input" type="text" name="title" maxlength="100" placeholder="如：晚间新闻串联单" required></div>
            </div>
            <div class="field">
              <label class="label is-small mb-0">打印模板</label>
              <div class="control">
                <span class="select is-fullwidth">
                  <select name="tpl_id" id="rdTplSel2">
<%
If tplCnt = 0 Then
%>
                    <option value="0" data-defcol="">（暂无模板，可稍后在模板管理创建）</option>
<%
Else
    For ti = 0 To tplCnt - 1
%>
                    <option value="<%=tplIds(ti)%>" data-defcol="<%=RnHTM(tplDefcols(ti))%>"><%=RnHTM(tplNames(ti))%>（<%=RnScopeName(tplScopes(ti))%>）</option>
<%
    Next
End If
%>
                  </select>
                </span>
              </div>
            </div>
            <div class="field">
              <label class="label is-small mb-0">栏目（整单属性，条目留空即继承）</label>
              <div class="control">
                <input class="input" type="text" name="colname" id="rdColIn" list="rdColList" maxlength="50" placeholder="随模板自动带出，可修改">
              </div>
              <p class="help mb-0">同一播出单通常同属一个栏目；个别条目可在编排页单独覆盖。</p>
            </div>
            <datalist id="rdColList">
<%
Dim colPairsC, cpiC
If colCsv <> "" Then
    colPairsC = Split(colCsv, ",")
    For cpiC = 0 To UBound(colPairsC)
%>
              <option value="<%=RnHTM(colPairsC(cpiC))%>">
<%
    Next
End If
%>
            </datalist>
            <div class="field mb-0">
              <label class="label is-small mb-0">备注（选填）</label>
              <div class="control"><input class="input" type="text" name="remark" maxlength="255"></div>
            </div>
          </section>
          <footer class="modal-card-foot">
            <button type="submit" class="button is-link">创建并编排</button>
            <button type="button" class="button" data-close-create>取消</button>
          </footer>
        </form>
      </div>
    </div>


<!--#include file="pagefoot.asp"-->
<script src="js/ziputil.js?v=20260926"></script>
<script src="js/rundown.js?v=20261007"></script>
<% ' 结果区局部刷新（日期翻页 / 切日期 / 就地删除）：与搜索页、稿件库共用同一实现 %>
<script src="js/listlive.js?v=20261025"></script>
</body>
</html>
<%End If%>
