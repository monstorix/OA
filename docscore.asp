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

' 相邻月份与翻月链接参数：上月/下月快捷按钮使历史回顾一键可达
' （月份输入框太隐蔽，实测记者端难以发现可回看历史）；
' 编辑端翻月时保留当前记者筛选（jf），记者端无此参数
Dim mPrev, mNext, navQ
dTmp = CDate(m & "-01")
mPrev = Year(DateAdd("m", -1, dTmp)) & "-" & Right("0" & Month(DateAdd("m", -1, dTmp)), 2)
mNext = Year(DateAdd("m", 1, dTmp)) & "-" & Right("0" & Month(DateAdd("m", 1, dTmp)), 2)
If isEditor And jf <> "" And IsNumeric(jf) Then
    navQ = "&jf=" & Server.URLEncode(jf)
Else
    navQ = ""
End If

' score/doc_reporters 自适应（缺失时自动补建；失败则计分 UI 降级为提示）
Dim scoreOk
scoreOk = ScoreReady()

' 稿件总分（站点设置，管理中心可改）：编辑在其内分配给主记与合作记者
Dim totalScore
totalScore = ScoreTotal()

Dim strWhere, strSql, rs, isSaved
strWhere = " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' AND d.type = 0" & jfWhere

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

' 标题截断（超长加省略号）——与 gjgl/search 同口径
Function CutTextDb(ByVal s, ByVal n)
    Dim t
    t = s & ""
    If Len(t) > n Then t = Left(t, n) & "…"
    CutTextDb = t
End Function
%>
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
      <form method="get" action="docscore.asp" onsubmit="showPageLoading('正在筛选…');">
        <div class="field is-grouped">
          <div class="control">
            <a class="button is-small" href="docscore.asp?m=<%=mPrev%><%=navQ%>" title="查看上一月"><span class="icon is-small"><i data-lucide="chevron-left"></i></span><span>上月</span></a>
          </div>
          <div class="control">
            <input class="input is-small" type="month" name="m" value="<%=m%>" title="按提交月份筛选">
          </div>
          <div class="control">
            <a class="button is-small" href="docscore.asp?m=<%=mNext%><%=navQ%>" title="查看下一月"><span class="icon is-small"><i data-lucide="chevron-right"></i></span><span>下月</span></a>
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
<%End If%>
          <div class="control"><button class="button is-small is-link" type="submit"><span class="icon is-small"><i data-lucide="calendar"></i></span><span>按月查看</span></button></div>
        </div>
      </form>
    </div>

    <form method="post" action="savedocscore.asp" id="scoreForm">
      <input type="hidden" name="m" value="<%=m%>">
      <input type="hidden" name="pairs" value="<%=pairList%>">
      <div class="table-container">
      <table class="table is-fullwidth is-striped is-hoverable is-narrow">
        <thead>
        <tr>
          <th>记录号</th>
          <th>稿件标题</th>
          <th style="min-width:16em;">参与记者与得分</th>
          <% ' 平台列已移除：本页只统计标准稿件（type=0），恒为「标准」无信息量 %>
          <th>审稿状态</th>
<%If isEditor Then%><th style="width:6em;">预览</th><%End If%>
        </tr>
        </thead>
        <tbody>
<%
If pageIds = "" Then
%>
        <tr><td colspan="<%If isEditor Then%>5<%Else%>4<%End If%>" class="has-text-grey">该月份没有符合条件的稿件。</td></tr>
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
<script src="js/docscore.js?v=20261017"></script>
<%End If%>

<!--#include file="pagefoot.asp"-->
</body>
</html>
