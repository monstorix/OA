<%@ Language=VBScript CodePage=65001 %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' =====================================================================
' migrate_guide.asp — 旧系统数据迁移 · 分步引导（仅管理员）
'
' 与「迁移数据体检」的分工：
'   · 本页 = 面向运维的**分步引导**：7 个步骤怎么做、现在该做哪一步、
'     以及哪几步已完成（能探测的按数据库实况自动判定，不靠手工打勾）。
'   · admin_migrate.asp = 工具（迁移准备：工具包下载/生成配置/校验 + 各体检与迁移动作）。
'
' 判定口径（全部只读，不写库）：
'   第 ④ 步完成 ⇒ 第 ①~③ 步必然完成（③ 产出被 ④ 消费）
'   第 ⑤ 步完成 = doc_old 有正文的行数 = 总行数
'   第 ⑦ 步完成 = 待迁移 = 0
' 站点引擎按页面 mtime 缓存，改动本页后需重启引擎再验收。
' =====================================================================
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

Dim adminCur
adminCur = "migrate"
' pageTitle 由 pagehead.asp 声明（与迁移页一致）：此处只赋值、不重复 Dim
pageTitle = "管理中心 - 迁移分步引导"

' —— 只读查询助手（G3DB 优先；本页只读，无写操作）——
Function GQ(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If (Not g3Ready) And connReady Then Set r = conn.Execute(sql)
    Set GQ = r
End Function

' 取单个 COUNT（表/列不存在时返回 0，不抛错）
Function GCnt(ByVal sql)
    Dim r
    GCnt = 0
    On Error Resume Next
    Set r = GQ(sql)
    If Err.Number = 0 Then
        If Not (r Is Nothing) Then
            GCnt = DpValLng(r("cnt") & "")
            r.Close
            Set r = Nothing
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Function

' ================= 探测（只读）=================
Dim hasDocOld, hasMap, hasRepTbl, hasStatus, hasDocReporters
Dim oldTotal, oldFilled, oldMigrated, oldPending
Dim docTotal, docUnassigned

hasDocOld = DpHasTbl("doc_old")
hasMap = DpHasTbl("doc_old_map")
hasRepTbl = DpHasTbl("doc_reporters")
hasStatus = DpHasCol("doc", "status")
hasDocReporters = hasRepTbl

oldTotal = 0 : oldFilled = 0 : oldMigrated = 0 : oldPending = 0
If hasDocOld Then
    oldTotal = GCnt("SELECT COUNT(*) AS cnt FROM doc_old")
    oldFilled = GCnt("SELECT COUNT(*) AS cnt FROM doc_old WHERE DocContent IS NOT NULL AND DocContent <> ''")
End If
If hasMap Then
    oldMigrated = GCnt("SELECT COUNT(*) AS cnt FROM doc_old_map")
End If
oldPending = oldTotal - oldMigrated
If oldPending < 0 Then oldPending = 0
docTotal = GCnt("SELECT COUNT(*) AS cnt FROM doc")
docUnassigned = GCnt("SELECT COUNT(*) AS cnt FROM doc WHERE Reporter IS NULL OR Reporter = 0")

' ================= 每一步的状态 =================
' 状态：done=已完成 / doing=进行中 / wait=待做 / na=可选
Dim st1, st2, st3, st4, st5, st6, st7, st8
Dim doneCnt

st1 = "wait" : st2 = "wait" : st3 = "wait" : st4 = "wait"
st5 = "wait" : st6 = "wait" : st7 = "wait" : st8 = "wait"

If oldTotal > 0 Then st1 = "done" : st2 = "done" : st3 = "done"
If hasDocOld Then
    If oldTotal > 0 Then
        st4 = "done"
    Else
        st4 = "doing"
    End If
End If
If st4 = "done" Then
    If oldFilled >= oldTotal Then
        st5 = "done"
    ElseIf oldFilled > 0 Then
        st5 = "doing"
    Else
        st5 = "doing"
    End If
End If
If hasRepTbl And hasStatus Then st6 = "done"
If st4 = "done" Then
    If oldMigrated > 0 And oldPending = 0 Then
        st7 = "done"
    ElseIf oldMigrated > 0 Then
        st7 = "doing"
    Else
        st7 = "doing"
    End If
End If
If st7 = "done" Then
    If docUnassigned = 0 Then
        st8 = "done"
    Else
        st8 = "doing"
    End If
End If

doneCnt = 0
Dim allSt, si
allSt = Array(st1, st2, st3, st4, st5, st6, st7)
For si = 0 To UBound(allSt)
    If allSt(si) = "done" Then doneCnt = doneCnt + 1
Next
Dim pct : pct = 0
If UBound(allSt) + 1 > 0 Then pct = Int(doneCnt * 100 / (UBound(allSt) + 1))

' 现在该做哪一步 / 一句话结论
Dim nowTip, headCls
nowTip = "" : headCls = "is-info"
If Not hasDocOld And oldTotal = 0 Then
    headCls = "is-warning"
    nowTip = "尚未开始导入：请先在 Windows 上按第 ①~④ 步运行离线工具包（工具包在「迁移准备」里下载）。"
ElseIf st4 = "done" And oldFilled = 0 Then
    headCls = "is-warning"
    nowTip = "元数据已导入 " & oldTotal & " 行，正文还没开始转换：请运行第 ⑤ 步 migrate.cmd convert。"
ElseIf st5 = "doing" And oldFilled < oldTotal Then
    headCls = "is-info"
    nowTip = "正文转换进行中（" & oldFilled & "/" & oldTotal & "）：再运行一次 migrate.cmd convert 可补齐剩余（自动跳过已完成）。"
ElseIf st5 = "done" And st6 <> "done" Then
    nowTip = "正文已齐备：请到「迁移数据体检 → 结构体检 / 数据转换」各点一次「执行转换」，然后开始迁入。"
ElseIf st6 = "done" And st7 <> "done" Then
    nowTip = "可以迁入了：请到「迁移数据体检 → 旧库迁移」点「开始迁移」（可重复执行，中断可续跑）。"
ElseIf st7 = "done" And st8 <> "done" Then
    headCls = "is-info"
    nowTip = "稿件已全部迁入。还剩 " & docUnassigned & " 篇无主稿件：可在「无主指定」批量指派，或确认可接受后直接收尾。"
ElseIf st7 = "done" Then
    headCls = "is-success"
    nowTip = "迁移已完成：稿件全部迁入，且无主稿件已处理完。请按验收 3 条做最后对账后收尾。"
End If

' 步骤渲染：统一输出「编号/标题/在哪做/怎么做/正常结果/状态」
Dim stepHtml
stepHtml = ""
Sub AddStep(ByVal no, ByVal title, ByVal whereTxt, ByVal howTxt, ByVal expectTxt, ByVal st, ByVal linkTxt, ByVal linkHref, ByVal noteTxt)
    Dim cls, badge, li
    Select Case st
        Case "done" : cls = "is-success" : badge = "已完成"
        Case "doing" : cls = "is-warning" : badge = "进行中"
        Case "na" : cls = "is-light" : badge = "可选"
        Case Else : cls = "is-light" : badge = "待做"
    End Select
    li = "<div class=""box py-3 mb-3"">" & vbCrLf & _
         "<div class=""is-flex is-align-items-center mb-1"">" & _
         "<span class=""tag " & cls & " is-light mr-2"">" & no & "</span>" & _
         "<strong>" & title & "</strong>" & _
         "<span class=""tag " & cls & " is-light ml-2"">" & badge & "</span></div>" & vbCrLf & _
         "<p class=""help mb-1""><span class=""has-text-grey"">在哪做：</span>" & whereTxt & "</p>" & vbCrLf & _
         "<p class=""help mb-1""><span class=""has-text-grey"">怎么做：</span>" & howTxt & "</p>" & vbCrLf & _
         "<p class=""help mb-1""><span class=""has-text-grey"">正常结果：</span>" & expectTxt & "</p>" & vbCrLf
    If noteTxt <> "" Then li = li & "<p class=""help mb-1 has-text-grey"">" & noteTxt & "</p>" & vbCrLf
    If linkHref <> "" Then li = li & "<a class=""button is-small is-light"" href=""" & linkHref & """>" & linkTxt & "</a>" & vbCrLf
    li = li & "</div>" & vbCrLf
    stepHtml = stepHtml & li
End Sub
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
    <div class="page-head is-flex is-align-items-center mb-3">
      <h1 class="title is-4 mb-0">管理中心 · 迁移分步引导</h1>
    </div>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">

        <div class="notification <%=headCls%> is-light py-2">
          <strong>当前进度：<%=doneCnt%> / <%=UBound(allSt) + 1%> 步</strong>　<%=nowTip%>
        </div>
        <progress class="progress is-link mb-3" value="<%=doneCnt%>" max="<%=UBound(allSt) + 1%>"><%=pct%>%</progress>

        <p class="help mb-3">
          本页按数据库实况<strong>自动判定</strong>进度（第 ①~③ 步在 Access 里完成，本页无法直接探测，
          以第 ④ 步的结果为准）。工具包下载与配置生成在
          <a href="admin_migrate.asp#migP0">迁移准备</a>；
          详细操作手册可
          <a href="migrate/README.md" download>下载 README.md</a>。
        </p>

        <%
        Call AddStep("①", "过渡迁移（Access）", "装有 Access 的 Windows 电脑", _
             "打开旧库<strong>副本</strong> → <code>Alt+F11</code> → 导入 <code>DataMigrate.bas</code> → 运行 <code>Migrate_Doc_TransitionalData</code>", _
             "弹窗显示记者匹配统计；库内新增 <code>Reporter / modder / status</code> 三列（并留日志表 tbl_MigrationLog）", _
             st1, "", "", "本步会修改库结构，务必只在副本上运行；匹配不上的条目会记入日志，不影响后续。")
        Call AddStep("②", "导出正文（Access）", "同上（Access 副本）", _
             "导入 <code>ExportOLE.bas</code> → 运行 <code>ExtractOLEObjects</code>", _
             "工作目录下 <code>ExportedFiles\</code> 出现一批 <code>&lt;编号&gt;.doc</code>，数量≈旧库稿件数", _
             st2, "", "", "纯磁盘导出，通常几分钟。")
        Call AddStep("③", "导出元数据（Access）", "同上（Access 副本）", _
             "导入 <code>ExportDocMeta.bas</code> → 运行 <code>ExportDocMeta</code>", _
             "弹窗显示导出行数；生成 <code>out\import_meta.sql</code> 与 <code>meta_report.txt</code>", _
             st3, "", "", "记住弹窗里的行数——第 ④ 步会拿它跟中间表对账。")
        Call AddStep("④", "导入元数据（命令行）", "Windows 命令行（工具包目录）", _
             "<code>set MYSQL_PWD=口令</code> 后执行 <code>migrate.cmd meta</code>", _
             "<code>元数据导入完成</code> + <code>doc_old 行数：0 → N</code>，并显示与元数据报告的对账", _
             st4, "去「迁移准备」拿工具包/配置", "admin_migrate.asp#migP0", _
             IIf(st4 = "done", "已导入 <strong>" & oldTotal & "</strong> 行", "失败时看 <code>out\meta_import_stderr.log</code>。"))
        Call AddStep("⑤", "转换并入正文（命令行，最耗时）", "Windows 命令行（工具包目录）", _
             "先小样：<code>migrate.cmd convert -Limit 20</code>；确认无误后全量：<code>migrate.cmd convert</code>", _
             "日志出现 <code>对账: 应并入=N　孤儿跳过=0</code>；网页端「已有正文」逐步等于总行数", _
             st5, "", "", _
             "中断可**直接重跑**（自动跳过已完成）；要全量重跑加 <code>-NoResume</code>；孤儿数不为 0 通常是第 ④ 步没导入好。" & _
             IIf(oldTotal > 0, "（当前已有正文 <strong>" & oldFilled & " / " & oldTotal & "</strong> 行）", ""))
        Call AddStep("⑥", "结构体检 + 数据转换（网页）", "管理中心 → 迁移数据体检", _
             "「结构体检」点一次<strong>执行转换</strong>；再切到「数据转换」点一次<strong>执行转换</strong>", _
             "缺失的列/表被补建，主记者绑定与自愈完成（幂等，可重复点）", _
             st6, "打开迁移数据体检", "admin_migrate.asp#migP1", _
             IIf(st6 = "done", "结构已就绪（doc_reporters 与 doc.status 均在）。", "全新站点可先在这里建表（含中间表 doc_old）。"))
        Call AddStep("⑦", "旧库迁移（网页）", "管理中心 → 迁移数据体检 → 旧库迁移", _
             "点<strong>开始迁移</strong>（每批 200 篇自动连续执行到完成，可中断续跑）", _
             "「待迁移」变为 <strong>0</strong>，稿件出现在稿件库中；台账 doc_old_map 记录对应关系", _
             st7, "开始迁入", "admin_migrate.asp#migP3", _
             IIf(oldTotal > 0, "（当前已迁入 <strong>" & oldMigrated & " / " & oldTotal & "</strong> 行）", ""))
        Call AddStep("⑧", "收尾：无主指定 / 新媒标记（可选）", "管理中心 → 迁移数据体检", _
             "「无主指定」批量指派主记者；「新媒标记」按标题回填稿件类型", _
             "无主稿件为 0；稿件类型符合预期（新媒标记会覆盖手工指定的类型，执行前确认口径）", _
             st8, "处理无主稿件", "admin_migrate.asp#migP4", _
             IIf(docUnassigned = 0, "当前无主稿件 0 篇。", "当前无主稿件 <strong>" & docUnassigned & "</strong> 篇。"))
        %>

        <%=stepHtml%>

        <div class="box">
          <h2 class="title is-6">验收 3 条（迁移正确的判据）</h2>
          <ol class="help mb-0" style="list-style:decimal;padding-left:1.4rem;">
            <li>元数据对账：<code>meta_report.txt</code> 的 <code>Rows</code> ≈ 中间表 <code>doc_old</code> 行数（当前 <strong><%=oldTotal%></strong> 行）；</li>
            <li>正文对账：转换日志出现 <code>应并入=N  孤儿跳过=0</code>（当前已有正文 <strong><%=oldFilled%></strong> 行）；</li>
            <li>迁入对账：「旧库迁移」待迁移 = 0（当前待迁移 <strong><%=oldPending%></strong> 行），无主稿件已处理（当前 <strong><%=docUnassigned%></strong> 篇）。</li>
          </ol>
        </div>

        <div class="buttons mt-4">
          <a class="button is-link" href="admin_migrate.asp#migP0">迁移准备（工具包/配置/校验）</a>
          <a class="button is-light" href="admin_migrate.asp">迁移数据体检</a>
        </div>
        <p class="help">遇到问题：先查操作手册的「出问题怎么办」一节（<a href="migrate/README.md" download>下载 README.md</a>）；
          需要协助时请提供 <code>out\report-*.txt</code>、<code>out\meta_report.txt</code> 与 <code>doc_work\convert_p*.log</code> 末尾。</p>

      </div>
    </div>
  </div>
</section>
<!--#include file="pagefoot.asp"-->
</body>
</html>
