<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docscore.asp — 稿件计分与统计（集中管理页）
' 角色：
'   编辑/管理员（bj/admin）：当月「标准」稿件的统一打分（一稿多记分别打分、
'                           批量保存）、按月与记者筛选、正文快速预览弹窗、
'                           月度 XLS 报表入口
'   记者（jz）：只读查看自己参与稿件的数据与得分统计（按月筛选），无打分权
' 归属月：按提交时间 Docdata 的年月（记者当月工作量口径）
' 统计口径：仅计标准稿件（type=0），新媒稿件不参与计分
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim isEditor
isEditor = (Session("jb") = "bj" Or Session("jb") = "admin")

' —— 月份参数（规范化 YYYY-MM；非法回退当月）——
' 【中价值组件盘点 · 日期】DateNorm（docplain 共享助手，mode="month"）替代
' IsDate(m & "-01")：美式区域会把 "09-03" 歧义解析为 2001-09-03（旧逻辑
' ?m=09-03 静默显示 2001-09 月报）；失败回退当月
Dim m, dTmp
m = DateNorm(Request.QueryString("m"), "month")
If m = "" Then
    m = Year(Now()) & "-" & Right("0" & Month(Now()), 2)
End If

' —— 记者筛选（仅编辑/管理员；按绑定表判定）——
Dim jf, jfWhere
jf = Trim(Request.QueryString("jf") & "")
jfWhere = ""
If Not isEditor Then
    jfWhere = " AND d.id IN (SELECT doc_id FROM doc_reporters WHERE user_id = " & CLng(Session("user_id")) & ")"
ElseIf IsNumeric(jf) And jf <> "" Then
    jfWhere = " AND d.id IN (SELECT doc_id FROM doc_reporters WHERE user_id = " & CLng(jf) & ")"
End If

' —— 类型标签筛选（仅编辑/管理员）——
' 目的：集中给某一类稿件（如「时政」）打分。**专栏标签不参与筛选**——专栏稿件无需打分，
' 列表里的标签列只是展示参考。选项在服务端一次性读入数组：rsU 游标在页面后段才开启，
' 若在其后再发查询会成为嵌套游标，故这里先取完（数组供 HTML 段渲染选项）
Dim tg, tgWhere, tagKindOn, rsTK
tg = Trim(Request.QueryString("tg") & "")
tgWhere = ""
If isEditor And tg <> "" And IsNumeric(tg) Then
    ' 严格按「类型标签」放行：即便有人手改 URL 传专栏/平台标签 id 也不参与筛选
    ' （专栏稿件无需打分；平台归属派生自 doc.type 不是标签行）
    Set rsTK = Nothing
    If g3Ready Then Set rsTK = g3.Query("SELECT kind+0 AS kN FROM tags WHERE id=" & CLng(tg))
    If Not g3Ready Or IsEmpty(rsTK) Then Set rsTK = conn.Execute("SELECT kind+0 AS kN FROM tags WHERE id=" & CLng(tg))
    If Not IsEmpty(rsTK) Then
        If Not rsTK.EOF Then
            If CLng("0" & (rsTK("kN") & "")) = 2 Then
                tgWhere = " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id = " & CLng(tg) & ")"
            Else
                tg = ""
            End If
        End If
        rsTK.Close
        Set rsTK = Nothing
    End If
End If
Dim ttIds, ttNames, ttCnt2, rsTT
ttCnt2 = 0
ReDim ttIds(49)
ReDim ttNames(49)
tagKindOn = TagKindReady()
If isEditor And tagKindOn Then
    Set rsTT = Nothing
    If g3Ready Then Set rsTT = g3.Query("SELECT id, name FROM tags WHERE kind=2 ORDER BY id LIMIT 50")
    If Not g3Ready Or IsEmpty(rsTT) Then Set rsTT = conn.Execute("SELECT id, name FROM tags WHERE kind=2 ORDER BY id LIMIT 50")
    If Not IsEmpty(rsTT) Then
        Do While Not rsTT.EOF
            If ttCnt2 > 49 Then Exit Do
            ttIds(ttCnt2) = CLng(rsTT("id") & "")
            ttNames(ttCnt2) = rsTT("name") & ""
            ttCnt2 = ttCnt2 + 1
            rsTT.MoveNext
        Loop
        rsTT.Close
        Set rsTT = Nothing
    End If
End If

' 表格列宽（固定布局按百分比；两组各凑满 100%）——记分区因此稳定落在右侧，
' 不再像自动布局那样把余量堆在记分区右边
Dim wId, wTitle, wTags, wScore, wStat, wAct
If isEditor Then
    wId = "7%"
    wTitle = "25%"
    wTags = "18%"
    wScore = "24%"
    wStat = "14%"
    wAct = "12%"
Else
    wId = "8%"
    wTitle = "32%"
    wTags = "20%"
    wScore = "26%"
    wStat = "14%"
    wAct = ""
End If

' 标签底色白名单化（与稿件库/搜索页同款，保证徽章背景色安全）
Function TagColor(ByVal c)
    Dim tC, jC, chC, okC
    tC = Trim(c & "")
    If tC = "" Then
        TagColor = "#E5ECF9"
        Exit Function
    End If
    okC = True
    For jC = 1 To Len(tC)
        chC = Mid(tC, jC, 1)
        If InStr("#0123456789abcdefABCDEF", chC) = 0 Then
            okC = False
            Exit For
        End If
    Next
    If okC And Len(tC) <= 7 Then
        TagColor = tC
    Else
        TagColor = "#E5ECF9"
    End If
End Function

' 相邻月份与翻月链接参数：上月/下月快捷按钮使历史回顾一键可达
' （月份输入框太隐蔽，实测记者端难以发现可回看历史）；
' 编辑端翻月时保留当前记者筛选（jf），记者端无此参数
Dim mPrev, mNext, navQ
dTmp = CDate(m & "-01")
mPrev = Year(DateAdd("m", -1, dTmp)) & "-" & Right("0" & Month(DateAdd("m", -1, dTmp)), 2)
mNext = Year(DateAdd("m", 1, dTmp)) & "-" & Right("0" & Month(DateAdd("m", 1, dTmp)), 2)
' 翻月链接保留当前筛选（记者 + 类型标签），否则翻月即丢筛选条件
navQ = ""
If isEditor Then
    If jf <> "" And IsNumeric(jf) Then navQ = navQ & "&jf=" & Server.URLEncode(jf)
    If tg <> "" And IsNumeric(tg) Then navQ = navQ & "&tg=" & Server.URLEncode(tg)
End If

' score/doc_reporters 自适应（缺失时自动补建；失败则计分 UI 降级为提示）
Dim scoreOk
scoreOk = ScoreReady()

' 稿件总分（站点设置，管理中心可改）：编辑在其内分配给主记与合作记者
Dim totalScore
totalScore = ScoreTotal()

Dim strWhere, strSql, rs, isSaved
strWhere = " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' AND d.type = 0" & jfWhere & tgWhere

' —— 统计（精炼整合）：当月稿件数全员展示；记者另展示本人合计得分。
'    原「已评稿次数」「全体记者合计得分」不实用，已去除；编辑端计数
'    不再 LEFT JOIN（统计仅需稿件数，查询更轻）——
Dim cntDocs, mineScore, rsStat
If isEditor Then
    Set rsStat = Nothing
    If g3Ready Then Set rsStat = g3.Query("SELECT COUNT(*) AS cnt FROM doc d" & strWhere)
    If Not g3Ready Or IsEmpty(rsStat) Then Set rsStat = conn.Execute("SELECT COUNT(*) AS cnt FROM doc d" & strWhere)
    cntDocs = CLng(rsStat("cnt") & "")
    rsStat.Close
    Set rsStat = Nothing
    mineScore = ""
Else
    Set rsStat = Nothing
    If g3Ready Then Set rsStat = g3.Query("SELECT COUNT(DISTINCT d.id) AS cnt, COALESCE(SUM(dr.score),0) AS mine" & _
                              " FROM doc d LEFT JOIN doc_reporters dr ON dr.doc_id = d.id AND dr.user_id = " & _
                              CLng(Session("user_id")) & strWhere)
    If Not g3Ready Or IsEmpty(rsStat) Then Set rsStat = conn.Execute("SELECT COUNT(DISTINCT d.id) AS cnt, COALESCE(SUM(dr.score),0) AS mine" & _
                              " FROM doc d LEFT JOIN doc_reporters dr ON dr.doc_id = d.id AND dr.user_id = " & _
                              CLng(Session("user_id")) & strWhere)
    cntDocs = CLng(rsStat("cnt") & "")
    mineScore = rsStat("mine") & ""
    If mineScore = "" Then mineScore = "0"
    rsStat.Close
    Set rsStat = Nothing
End If

' —— 明细（当月数量有限，LIMIT 500 兜底防御）——
strSql = "SELECT d.id, d.DocTitle, d.status+0 AS statusNum, d.Docdata" & _
         " FROM doc d" & strWhere & _
         " ORDER BY d.id DESC LIMIT 500"
' 【G3DB 迁移】列表查询走 G3DB（g3conn.asp），不可用/失败回退 ADODB 旧路径。
' G3DB 结果集 forward-only、MoveFirst 为静默无操作（2026-09-24 探针实证）——
' 两路统一废除「收集 pageIds 后 MoveFirst 回扫」：首遍即把行字段收进 rowMap
' （doc_id → 字段数组），pageIds 保持插入顺序，渲染按序回放，两路代码一致
If g3Ready Then
    Set rs = g3.Query(strSql)
Else
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If
If IsEmpty(rs) Then
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If

' —— 绑定记者 × 分数一次性预取（消除逐行 N+1）——
' repMap(doc_id) → 该稿绑定记者的渲染片段（编辑=分配输入；记者=只读文本）
' repCnt/repNames/repUids：每稿参与人数 / 名单 / 用户集合——
'   参与人数 >3 的综合报道按规章不计分（编辑端不渲染输入、不进入保存清单，
'   保存端同样拒绝，双端一致）；渲染片段在循环后统一后处理（徽章替换/合计行追加）
' pairs：保存端所需「docId_uid」对清单（规避 Form.Key 枚举的跨平台写法），
'   仅含可计分（≤3 人）稿件
Dim pageIds, firstId, rsDR, repMap, curId, repCnt, repNames, repUids, curUids
Dim pairList, k1
Dim rowMap, rowOrder, rid, rowArr
Set rowMap = Server.CreateObject("Scripting.Dictionary")
rowOrder = Array()
pageIds = ""
firstId = True
Do While Not rs.EOF
    If Not firstId Then pageIds = pageIds & ","
    pageIds = pageIds & CLng(rs("id"))
    firstId = False
    rowMap(CLng(rs("id"))) = Array(rs("id"), rs("DocTitle") & "", rs("statusNum") & "")
    rs.MoveNext
Loop
If pageIds <> "" Then rowOrder = Split(pageIds, ",")
rs.Close
Set rs = Nothing

' —— 标签徽章一次性预取（与稿件库同款：单条 IN 查询 + 同形徽章，消除逐行 N+1）——
' 类型标签（kind=2）与专栏标签同列展示：专栏稿件无需打分，该列仅作参考。
' kind 列未就绪时按「全部当专栏」降级（与全站口径一致）
Dim tagMap, rsTg, kindSql2, curTagDoc, curTagHtml
Set tagMap = Server.CreateObject("Scripting.Dictionary")
If pageIds <> "" Then
    If tagKindOn Then
        kindSql2 = "t.kind+0 AS kN"
    Else
        kindSql2 = "3 AS kN"
    End If
    Set rsTg = Nothing
    If g3Ready Then Set rsTg = g3.Query("SELECT dt.doc_id, t.name, t.color, " & kindSql2 & " FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    If Not g3Ready Or IsEmpty(rsTg) Then Set rsTg = conn.Execute("SELECT dt.doc_id, t.name, t.color, " & kindSql2 & " FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    If Not IsEmpty(rsTg) Then
        Do While Not rsTg.EOF
            curTagDoc = CLng(rsTg("doc_id"))
            curTagHtml = ""
            If tagMap.Exists(curTagDoc) Then curTagHtml = tagMap(curTagDoc)
            If CLng("0" & (rsTg("kN") & "")) = 2 Then
                curTagHtml = curTagHtml & "<span class=""tag has-icon tag-badge tag-type"" style=""background:" & TagColor(rsTg("color") & "") & """ title=""类型标签""><i data-lucide=""tag""></i>" & Server.HTMLEncode(rsTg("name") & "") & "</span> "
            Else
                curTagHtml = curTagHtml & "<span class=""tag has-icon tag-badge tag-col"" style=""background:" & TagColor(rsTg("color") & "") & """ title=""专栏标签""><i data-lucide=""hash""></i>" & Server.HTMLEncode(rsTg("name") & "") & "</span> "
            End If
            tagMap(curTagDoc) = curTagHtml
            rsTg.MoveNext
        Loop
        rsTg.Close
        Set rsTg = Nothing
    End If
End If

Set repMap = Server.CreateObject("Scripting.Dictionary")
Set repCnt = Server.CreateObject("Scripting.Dictionary")
Set repNames = Server.CreateObject("Scripting.Dictionary")
Set repUids = Server.CreateObject("Scripting.Dictionary")
pairList = ""
If pageIds <> "" And scoreOk Then
    ' 预取走 G3DB（g3conn.asp），失败回退 ADODB（两路输出一致）
    Set rsDR = Nothing
    If g3Ready Then Set rsDR = g3.Query("SELECT dr.doc_id, dr.user_id, u.username AS rname, dr.score" & _
                            " FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id" & _
                            " WHERE dr.doc_id IN (" & pageIds & ") ORDER BY dr.doc_id, dr.user_id")
    If IsEmpty(rsDR) Then Set rsDR = conn.Execute("SELECT dr.doc_id, dr.user_id, u.username AS rname, dr.score" & _
                            " FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id" & _
                            " WHERE dr.doc_id IN (" & pageIds & ") ORDER BY dr.doc_id, dr.user_id")
    Do While Not rsDR.EOF
        curId = CLng(rsDR("doc_id"))
        If repCnt.Exists(curId) Then
            repCnt(curId) = repCnt(curId) + 1
            repNames(curId) = repNames(curId) & "、" & Server.HTMLEncode(rsDR("rname") & "")
        Else
            repCnt(curId) = 1
            repNames(curId) = Server.HTMLEncode(rsDR("rname") & "")
            Set repUids(curId) = Server.CreateObject("Scripting.Dictionary")
            repMap(curId) = ""
        End If
        Set curUids = repUids(curId)
        curUids(CLng(rsDR("user_id"))) = True
        If isEditor Then
            ' 分配输入：整数 0~总分（保存端校验合计=总分），实时合计由 docscore.js 计算
            repMap(curId) = repMap(curId) & _
                      "<div class=""is-flex is-align-items-center mb-1"" style=""gap:.35rem;"">" & _
                      "<span style=""min-width:5.5em;display:inline-block;"">" & Server.HTMLEncode(rsDR("rname") & "") & "</span>" & _
                      "<input class=""input is-small score-input"" type=""number"" step=""1"" min=""0"" max=""" & totalScore & """" & _
                      " name=""s_" & curId & "_" & CLng(rsDR("user_id")) & """ data-doc=""" & curId & """ value=""" & Server.HTMLEncode(rsDR("score") & "") & """ placeholder=""—"" title=""" & Server.HTMLEncode(rsDR("rname") & "") & """></div>"
        ElseIf Trim(rsDR("score") & "") = "" Then
            ' 只读展示：未打分统一显示「尚未评分」（原「XX： 分」空值语义不明）
            repMap(curId) = repMap(curId) & "<div class=""mb-1""><span class=""has-text-grey"">" & Server.HTMLEncode(rsDR("rname") & "") & "：</span>" & _
                      "<span class=""has-text-grey"">尚未评分</span></div>"
        Else
            repMap(curId) = repMap(curId) & "<div class=""mb-1""><span class=""has-text-grey"">" & Server.HTMLEncode(rsDR("rname") & "") & "：</span>" & _
                      "<strong>" & Server.HTMLEncode(rsDR("score") & "") & " 分</strong></div>"
        End If
        rsDR.MoveNext
    Loop
    rsDR.Close
    Set rsDR = Nothing

    ' —— 循环后处理：>3 人综合报道 → 不计分徽章（替换输入/分数渲染）；
    '    ≤3 人且编辑登录 → 追加实时合计行并生成保存配对清单 ——
    Dim uidKey
    k1 = 0
    For Each curId In repCnt.Keys
        If repCnt(curId) > 3 Then
            repMap(curId) = "<div class=""mb-1""><span class=""tag is-warning is-light"" title=""参与记者：" & repNames(curId) & """>" & _
                            "综合报道（" & repCnt(curId) & " 名记者）· 不计分</span></div>"
        ElseIf isEditor Then
            For Each uidKey In repUids(curId).Keys
                If k1 > 0 Then pairList = pairList & ","
                pairList = pairList & curId & "_" & uidKey
                k1 = k1 + 1
            Next
            repMap(curId) = repMap(curId) & _
                      "<div class=""is-flex is-align-items-center"">" & _
                      "<span class=""is-size-7 has-text-grey"">分配合计</span>" & _
                      "<span class=""tag is-small is-light ds-sum mx-1"" data-doc=""" & curId & """ data-total=""" & totalScore & """>0</span>" & _
                      "<span class=""is-size-7 has-text-grey"">/ " & totalScore & " 分</span></div>"
        End If
    Next
End If

' 记者下拉数据（编辑/管理员筛选用）：仅列当前所选月份已有绑定稿件的记者
' （口径与列表一致：type=0 + 按绑定表归属）——历史记者/全量注册名单
' 不利于筛选，下拉只出现本月确实有稿可选的人
Dim rsU
If isEditor Then
    Set rsU = Nothing
    If g3Ready Then Set rsU = g3.Query("SELECT DISTINCT u.id, u.username FROM oauser u" & _
                           " INNER JOIN doc_reporters dr ON dr.user_id = u.id" & _
                           " INNER JOIN doc d ON d.id = dr.doc_id" & _
                           " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' AND d.type = 0" & _
                           " ORDER BY u.username ASC")
    If Not g3Ready Or IsEmpty(rsU) Then Set rsU = conn.Execute("SELECT DISTINCT u.id, u.username FROM oauser u" & _
                           " INNER JOIN doc_reporters dr ON dr.user_id = u.id" & _
                           " INNER JOIN doc d ON d.id = dr.doc_id" & _
                           " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' AND d.type = 0" & _
                           " ORDER BY u.username ASC")
End If

isSaved = (Request.QueryString("saved") & "" = "1")

' 局部刷新模式（ajax=1 + 请求头 X-SR-Part: 1）：只输出结果区 #srResult，不输出绝对外框
' （head/nav/section/container/预览浮窗/脚本）——切换月份时不再整页重绘，减少视觉闪烁。
' 【片段边界原则】凡随查询参数变化的内容都必须在片段内：月份导航链接、导出链接、统计数字、
' 记者/类型下拉的选中态、计分表与吸底条。放在外壳里会一直停留在「上次整页加载」的参数上
' （曾出现的缺陷：切月后再点上月/下月原地不动）。与 search/gjgl/rundown 同一套约定
' （前端 js/listlive.js 共用；外壳里确需随参数更新的元素用其「外壳镜像」机制）。
Dim ajaxReq
ajaxReq = (Trim(Request.QueryString("ajax") & "") = "1" _
    And Trim(Request.ServerVariables("HTTP_X_SR_PART") & "") = "1")

' 标题截断（超长加省略号）——与 gjgl/search 同口径
Function CutTextDb(ByVal s, ByVal n)
    Dim t
    t = s & ""
    If Len(t) > n Then t = Left(t, n) & "…"
    CutTextDb = t
End Function
%>
<% ' —— 外壳起点：局部刷新模式一律跳过（只留结果区 #srResult）—— %>
<%If Not ajaxReq Then%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "稿件计分" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
<% ' —— 外壳终点：绝对外框到此结束，**片段从这里开始**。
   ' 凡「随查询参数变化」的内容必须在片段内，否则局部刷新后外壳仍是旧参数渲染的：
   ' 上月/下月链接会一直指向同一目标（表现为「切过一次后再点原地不动」），导出链接与
   ' 统计数字也会停留在旧月份。故片段含：页头（统计/导出/保存）+ 提示 + 月份筛选框
   ' + 计分表单 + 表格 + 吸底条；预览浮窗与脚本留在尾部外壳，避免重复初始化。 %>
<%End If%>
    <% ' 结果区容器：js/listlive.js 局部刷新时整块替换此节点。
       ' 月份框、记者/类型下拉都在片段内 → **不需要 data-live-sync**（服务端按当前 URL
       ' 重新渲染，选中态天然正确）；data-live-form 仍保留，供 listLiveSubmit 读取表单 %>
    <div id="srResult" data-live-page="docscore.asp" data-live-form="dsMonthForm">
    <div class="page-head">
      <h1 class="title is-4">稿件计分<%If Not isEditor Then%> · 我的统计<%End If%></h1>
      <div class="page-head-actions">
          <% ' 统计精炼整合：当月稿件数全员；记者另见本人合计（原统计卡片行与
             ' 口径提示已去除，数字内联到报表下载按钮左侧，节省纵向空间） %>
          <span class="is-size-7 has-text-grey mr-2">当月稿件 <strong class="has-text-dark"><%=cntDocs%></strong></span>
          <%If Not isEditor Then%>
          <span class="is-size-7 has-text-grey mr-2">本人合计 <strong class="has-text-dark"><%=mineScore%></strong> 分</span>
          <%End If%>
<%If isEditor Then%>
          <% ' download 属性必须带值（score_月份.xls）且不可省略：
             ' ① pageload.js 对带 download 属性的链接不弹加载遮罩——附件响应
             '    不发生页面导航，遮罩将无人关闭、永久停留；
             ' ② 空值 download 会让部分浏览器忽略 Content-Disposition 的文件
             '    名、按 URL 存成 .asp；带值则双浏览器均以属性值为准命名 %>
          <a class="button is-link is-light" href="docscore_report.asp?m=<%=m%>" download="score_<%=m%>.xls" title="下载当月 XLS 报表"><span class="icon is-small"><i data-lucide="file-spreadsheet"></i></span><span>导出当月报表 (XLS)</span></a>
          <% ' 顶部保存入口（form 属性关联计分表单）：与底部吸底保存条双入口，
             ' 长表（几十~上百篇）时不必回滚到底部 %>
          <button class="button is-link" type="submit" form="scoreForm" title="保存本月计分（Ctrl+S）"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存计分</span></button>
<%End If%>
      </div>
    </div>

    <%If isSaved Then%><div class="notification is-success is-light py-2">计分已保存。</div><%End If%>
    <%If Request.QueryString("warn") & "" <> "" Then%><div class="notification is-warning is-light py-2">部分稿件未能保存（<%=Server.HTMLEncode(Request.QueryString("warn") & "")%>），其余已生效。</div><%End If%>
    <%If Not scoreOk Then%><div class="notification is-warning is-light py-2">数据库缺少计分表且自动创建未成功（可能账号无权限），请联系管理员手工初始化。</div><%End If%>

    <div class="box py-3">
      <% ' id/onsubmit：由 js/listlive.js 接管（按月查看走局部刷新，不再整页重绘）；
         ' data-noload：上月/下月链接同样局部刷新，避免全局遮罩弹出后无人关闭 %>
      <form id="dsMonthForm" method="get" action="docscore.asp" onsubmit="return listLiveSubmit(event);">
        <div class="field is-grouped">
          <div class="control">
            <a class="button is-small" data-noload href="docscore.asp?m=<%=mPrev%><%=navQ%>" title="查看上一月"><span class="icon is-small"><i data-lucide="chevron-left"></i></span><span>上月</span></a>
          </div>
          <div class="control">
            <input class="input is-small" type="month" name="m" value="<%=m%>" title="按提交月份筛选">
          </div>
          <div class="control">
            <a class="button is-small" data-noload href="docscore.asp?m=<%=mNext%><%=navQ%>" title="查看下一月"><span class="icon is-small"><i data-lucide="chevron-right"></i></span><span>下月</span></a>
          </div>
<%If isEditor Then%>
          <div class="control">
            <span class="select is-small">
              <select name="jf">
                <option value="">全部记者</option>
<%
Do While Not rsU.EOF
%>
                <option value="<%=CLng(rsU("id"))%>"<%If jf = CStr(CLng(rsU("id"))) Then%> selected<%End If%>><%=Server.HTMLEncode(rsU("username") & "")%></option>
<%
    rsU.MoveNext
Loop
rsU.Close
Set rsU = Nothing
%>
              </select>
            </span>
          </div>
          <% ' 类型标签筛选：只给该类稿件打分（专栏标签不参与——专栏稿件无需打分） %>
<%If tagKindOn And ttCnt2 > 0 Then%>
          <div class="control">
            <span class="select is-small">
              <select name="tg" title="按类型标签筛选：只显示该类稿件（如 时政），便于集中打分">
                <option value="">全部类型</option>
<%
Dim ttI
For ttI = 0 To ttCnt2 - 1
%>
                <option value="<%=ttIds(ttI)%>"<%If tg = CStr(ttIds(ttI)) Then%> selected<%End If%>><%=Server.HTMLEncode(ttNames(ttI))%></option>
<%
Next
%>
              </select>
            </span>
          </div>
<%End If%>
<%End If%>
          <div class="control"><button class="button is-small is-link" type="submit"><span class="icon is-small"><i data-lucide="calendar"></i></span><span>按月查看</span></button></div>
        </div>
      </form>
    </div>
    <form method="post" action="savedocscore.asp" id="scoreForm">
      <input type="hidden" name="m" value="<%=m%>">
      <input type="hidden" name="pairs" value="<%=pairList%>">
      <div class="table-container">
      <% ' 列宽用固定表格布局（.ds-table）按百分比分配：去掉平台列后各列不再由内容
         ' 争抢宽度，记分区因此稳定落在右侧（原自动布局把余量留在记分区右侧，观感松散）。
         ' 宽度随角色不同（记者端无预览列），两组各凑满 100% %>
      <table class="table is-fullwidth is-striped is-hoverable is-narrow ds-table">
        <thead>
        <tr>
          <th style="width:<%=wId%>;">记录号</th>
          <th style="width:<%=wTitle%>;">稿件标题</th>
          <% ' 类型/专栏标签列（与稿件管理表同款徽章同列展示）：专栏稿件无需打分，仅作参考 %>
          <th style="width:<%=wTags%>;">类型 / 专栏</th>
          <th style="width:<%=wScore%>;">参与记者与得分</th>
          <th style="width:<%=wStat%>;">审稿状态</th>
<%If isEditor Then%><th style="width:<%=wAct%>;">预览</th><%End If%>
        </tr>
        </thead>
        <tbody>
<%
If pageIds = "" Then
%>
        <tr><td colspan="<%If isEditor Then%>6<%Else%>5<%End If%>" class="has-text-grey">该月份没有符合条件的稿件。</td></tr>
<%
Else
    Dim rowId, stNum
    For Each rid In rowOrder
        rowArr = rowMap(CLng(rid))
        rowId = CLng(rowArr(0))
        stNum = rowArr(2)
        ' 【引擎规避 2.3.22】循环体内单行 If/Then/Else 改块状（编译器块栈缺陷）
        If stNum = "" Then
            stNum = 0
        Else
            stNum = CLng(stNum)
        End If
%>
        <tr>
          <td><%=rowId%></td>
          <td><%=Server.HTMLEncode(CutTextDb(rowArr(1), 24))%></td>
          <td class="td-tags"><%If tagMap.Exists(rowId) Then%><%=tagMap(rowId)%><%Else%><span class="has-text-grey">—</span><%End If%></td>
          <td><%If repMap.Exists(rowId) Then%><%=repMap(rowId)%><%Else%><span class="has-text-grey">未绑定记者</span><%End If%></td>
          <td><%If stNum = 1 Then%><span class="tag has-icon is-success is-light"><i data-lucide="check"></i>已通过</span><%ElseIf stNum = 2 Then%><span class="tag has-icon is-danger is-light"><i data-lucide="x"></i>未通过</span><%Else%><span class="tag has-icon is-warning is-light"><i data-lucide="clock"></i>未审</span><%End If%></td>
<%        If isEditor Then%>
          <td><button type="button" class="button is-small is-light" onclick="openPreview(<%=rowId%>);"><span class="icon is-small"><i data-lucide="eye"></i></span><span>预览</span></button></td>
<%        End If%>
        </tr>
<%
    Next
End If
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
%>
        </tbody>
      </table>
      </div>

<%If isEditor And scoreOk Then%>
      <% ' 吸底保存条：表格可达上百行，保存按钮固定在视口底部（sticky），
         ' 滚动到任何位置都能随时保存进度；左侧显示「是否有未保存改动」，
         ' 由 js/docscore.js 依据输入变化切换（提交时重置） %>
      <div class="score-actions" id="scoreBar">
        <span class="score-actions-state" id="scoreDirty">尚未修改</span>
        <span class="has-text-grey is-size-7">当月 <strong><%=cntDocs%></strong> 篇 · Ctrl+S 亦可保存</span>
        <span class="buttons mb-0 ml-auto">
          <button class="button is-link" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存本月计分</span></button>
        </span>
      </div>
<%End If%>
    </form>
    </div>
<% ' —— 尾部（容器闭合 + 预览浮窗 + 脚本）也属外壳，局部刷新一律跳过 —— %>
<%If Not ajaxReq Then%>
  </div>
</section>

<%If isEditor Then%>
<div class="modal" id="previewModal">
  <div class="modal-background" onclick="closePreview();"></div>
  <div class="modal-card">
    <header class="modal-card-head">
      <p class="modal-card-title">稿件预览</p>
      <button class="delete" type="button" aria-label="关闭" onclick="closePreview();"></button>
    </header>
    <section class="modal-card-body p-0">
      <iframe id="previewFrame" class="preview-frame" title="稿件内容预览" sandbox=""></iframe>
    </section>
  </div>
</div>
<script src="js/docscore.js?v=20261021"></script>
<%End If%>
<% ' 结果区局部刷新（按月查看 / 上月 / 下月）：与搜索页、稿件库、串联单共用同一实现 %>
<script src="js/listlive.js?v=20261027"></script>

<!--#include file="pagefoot.asp"-->
</body>
</html>
<%End If%>
