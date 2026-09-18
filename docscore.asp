<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docscore.asp — 稿件计分与统计（集中管理页）
' 角色：
'   编辑/管理员（bj/admin）：当月「全平台」稿件的统一打分（一稿多记分别打分、
'                           批量保存）、按月与记者筛选、正文快速预览弹窗、
'                           月度 XLS 报表入口
'   记者（jz）：只读查看自己参与稿件的数据与得分统计（按月筛选），无打分权
' 归属月：按提交时间 Docdata 的年月（记者当月工作量口径）
' 统计口径：仅计全平台稿件（type=0），新媒稿件不参与计分
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim isEditor
isEditor = (Session("jb") = "bj" Or Session("jb") = "admin")

' —— 月份参数（规范化 YYYY-MM；非法回退当月）——
Dim m, dTmp
m = Trim(Request.QueryString("m") & "")
If m = "" Or Not IsDate(m & "-01") Then
    m = Year(Now()) & "-" & Right("0" & Month(Now()), 2)
Else
    dTmp = CDate(m & "-01")
    m = Year(dTmp) & "-" & Right("0" & Month(dTmp), 2)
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

Dim strWhere, strSql, rs, isSaved
strWhere = " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' AND d.type = 0" & jfWhere

' —— 统计（当前筛选范围；稿件数按去重稿件，得分按绑定计分合计）——
Dim cntDocs, cntScored, sumScore, rsStat
Set rsStat = conn.Execute("SELECT COUNT(DISTINCT d.id) AS cnt, COUNT(dr.score) AS scored, COALESCE(SUM(dr.score),0) AS total" & _
                          " FROM doc d LEFT JOIN doc_reporters dr ON dr.doc_id = d.id" & strWhere)
cntDocs = CLng(rsStat("cnt") & "")
cntScored = CLng(rsStat("scored") & "")
sumScore = rsStat("total") & ""
If sumScore = "" Then sumScore = "0"
rsStat.Close
Set rsStat = Nothing

' —— 明细（当月数量有限，LIMIT 500 兜底防御）——
strSql = "SELECT d.id, d.DocTitle, d.status+0 AS statusNum, d.Docdata" & _
         " FROM doc d" & strWhere & _
         " ORDER BY d.id DESC LIMIT 500"
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open strSql, conn, 1, 1

' —— 绑定记者 × 分数一次性预取（消除逐行 N+1）——
' repMap(doc_id) → 该稿绑定记者的渲染片段（编辑=分数输入；记者=只读文本）与名单
' pairs：保存端所需「docId_uid」对清单（规避 Form.Key 枚举的跨平台写法）
Dim pageIds, firstId, rsDR, repMap, curId, curHtml, curNames, pairList
pageIds = ""
firstId = True
Do While Not rs.EOF
    If Not firstId Then pageIds = pageIds & ","
    pageIds = pageIds & CLng(rs("id"))
    firstId = False
    rs.MoveNext
Loop
If pageIds <> "" Then rs.MoveFirst
Set repMap = Server.CreateObject("Scripting.Dictionary")
pairList = ""
If pageIds <> "" And scoreOk Then
    Set rsDR = conn.Execute("SELECT dr.doc_id, dr.user_id, u.用户名 AS rname, dr.score" & _
                            " FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id" & _
                            " WHERE dr.doc_id IN (" & pageIds & ") ORDER BY dr.doc_id, dr.user_id")
    Do While Not rsDR.EOF
        curId = CLng(rsDR("doc_id"))
        curHtml = ""
        If repMap.Exists(curId) Then curHtml = repMap(curId)
        If pairList <> "" Then pairList = pairList & ","
        pairList = pairList & curId & "_" & CLng(rsDR("user_id"))
        If isEditor Then
            curHtml = curHtml & "<div class=""is-flex is-align-items-center mb-1"" style=""gap:.35rem;"">" & _
                      "<span style=""min-width:5.5em;display:inline-block;"">" & Server.HTMLEncode(rsDR("rname") & "") & "</span>" & _
                      "<input class=""input is-small score-input"" type=""number"" step=""0.1"" min=""0"" max=""10""" & _
                      " name=""s_" & curId & "_" & CLng(rsDR("user_id")) & """ value=""" & Server.HTMLEncode(rsDR("score") & "") & """ placeholder=""—"" title=""" & Server.HTMLEncode(rsDR("rname") & "") & """></div>"
        ElseIf Trim(rsDR("score") & "") = "" Then
            ' 只读展示：未打分统一显示「尚未评分」（原「XX： 分」空值语义不明）
            curHtml = curHtml & "<div class=""mb-1""><span class=""has-text-grey"">" & Server.HTMLEncode(rsDR("rname") & "") & "：</span>" & _
                      "<span class=""has-text-grey"">尚未评分</span></div>"
        Else
            curHtml = curHtml & "<div class=""mb-1""><span class=""has-text-grey"">" & Server.HTMLEncode(rsDR("rname") & "") & "：</span>" & _
                      "<strong>" & Server.HTMLEncode(rsDR("score") & "") & " 分</strong></div>"
        End If
        repMap(curId) = curHtml
        rsDR.MoveNext
    Loop
    rsDR.Close
    Set rsDR = Nothing
End If

' 记者下拉数据（编辑/管理员筛选用）
Dim rsU
If isEditor Then
    Set rsU = conn.Execute("SELECT id, 用户名 FROM oauser ORDER BY 用户名 ASC")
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
<style>
  .score-input { width: 5em; }
  .preview-frame { width: 100%; height: 70vh; border: 0; background: #fff; }
</style>
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="level mb-2">
      <div class="level-left">
        <div class="level-item"><h1 class="title is-4 mb-0">稿件计分<%If Not isEditor Then%> · 我的统计<%End If%></h1></div>
      </div>
      <div class="level-right">
        <div class="level-item">
<%If isEditor Then%>
          <a class="button is-link is-light mr-2" href="docscore_report.asp?m=<%=m%>" download title="下载当月 XLS 报表"><span class="icon is-small"><i data-lucide="file-spreadsheet"></i></span><span>导出当月报表 (XLS)</span></a>
<%End If%>
        </div>
      </div>
    </div>

    <%If isSaved Then%><div class="notification is-success is-light py-2">计分已保存。</div><%End If%>
    <%If Not scoreOk Then%><div class="notification is-warning is-light py-2">数据库缺少计分表且自动创建未成功（可能账号无权限），请联系管理员手工初始化。</div><%End If%>
    <div class="notification is-info is-light py-2 is-size-7">统计口径：仅计「全平台（电视）」稿件；得分按稿件分别计入每位参与记者名下。</div>

    <div class="columns is-multiline mb-2">
      <div class="column is-2-desktop is-half-mobile">
        <div class="card"><div class="card-content py-3"><p class="heading">当月稿件数</p><p class="title is-3 mb-0"><%=cntDocs%></p></div></div>
      </div>
      <div class="column is-2-desktop is-half-mobile">
        <div class="card"><div class="card-content py-3"><p class="heading">已评稿次数</p><p class="title is-3 mb-0"><%=cntScored%></p></div></div>
      </div>
      <div class="column is-2-desktop is-half-mobile">
        <div class="card"><div class="card-content py-3"><p class="heading">合计得分</p><p class="title is-3 mb-0"><%=sumScore%></p></div></div>
      </div>
    </div>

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
                <option value="<%=CLng(rsU("id"))%>"<%If jf = CStr(CLng(rsU("id"))) Then%> selected<%End If%>><%=Server.HTMLEncode(rsU("用户名") & "")%></option>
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

    <form method="post" action="savedocscore.asp" onsubmit="showPageLoading('正在保存计分…');">
      <input type="hidden" name="m" value="<%=m%>">
      <input type="hidden" name="pairs" value="<%=pairList%>">
      <div class="table-container">
      <table class="table is-fullwidth is-striped is-hoverable is-narrow">
        <thead>
        <tr>
          <th>记录号</th>
          <th>稿件标题</th>
          <th style="min-width:16em;">参与记者与得分</th>
          <th>类型</th>
          <th>审稿状态</th>
<%If isEditor Then%><th style="width:6em;">预览</th><%End If%>
        </tr>
        </thead>
        <tbody>
<%
If rs.EOF Then
%>
        <tr><td colspan="7" class="has-text-grey">该月份没有符合条件的稿件。</td></tr>
<%
Else
    Dim rowId, stNum
    Do While Not rs.EOF
        rowId = CLng(rs("id"))
        stNum = rs("statusNum") & ""
        If stNum = "" Then stNum = 0 Else stNum = CLng(stNum)
%>
        <tr>
          <td><%=rowId%></td>
          <td><%=Server.HTMLEncode(CutTextDb(rs("DocTitle") & "", 24))%></td>
          <td><%If repMap.Exists(rowId) Then Response.Write repMap(rowId) Else Response.Write "<span class=""has-text-grey"">未绑定记者</span>"%></td>
          <td><span class="tag is-info is-light">全平台</span></td>
          <td><%If stNum = 1 Then%><span class="tag has-icon is-success is-light"><i data-lucide="check"></i>已通过</span><%ElseIf stNum = 2 Then%><span class="tag has-icon is-danger is-light"><i data-lucide="x"></i>未通过</span><%Else%><span class="tag has-icon is-warning is-light"><i data-lucide="clock"></i>未审</span><%End If%></td>
<%        If isEditor Then%>
          <td><button type="button" class="button is-small is-light" onclick="openPreview(<%=rowId%>);"><span class="icon is-small"><i data-lucide="eye"></i></span><span>预览</span></button></td>
<%        End If%>
        </tr>
<%
        rs.MoveNext
    Loop
End If
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing
%>
        </tbody>
      </table>
      </div>

<%If isEditor And scoreOk Then%>
      <div class="ufield-actions">
        <button class="button is-link" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存本月计分</span></button>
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
<script>
function openPreview(id) {
  document.getElementById('previewFrame').src = 'docpreview.asp?id=' + id;
  document.getElementById('previewModal').classList.add('is-active');
}
function closePreview() {
  var m = document.getElementById('previewModal');
  m.classList.remove('is-active');
  document.getElementById('previewFrame').src = 'about:blank';
}
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closePreview();
});
</script>
<%End If%>

<!--#include file="pagefoot.asp"-->
</body>
</html>
