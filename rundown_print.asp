<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_print.asp — 串联单打印/核对视图（线上核对 + 线下打印手签）
' 模板解析顺序：?tpl= 指定 → 单据 tpl_id → 首个模板 → 内置默认形态；
' 模板被删时自动回退，绝不因模板缺失而不可打印。?blank=N 追加 N 行
' 空白手填行（0~20，线下补记用）。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If
If Not RnReady() Then
    RnRelease
    Response.Redirect "rundown.asp?msg=fail"
    Response.End
End If

Dim id, rsL, rdTitle, rdDateS, rdTplId, tplArr, blankRows, rdCol, hdTitle
Dim itIds, itCols, itTitles, itReps, itDurs, itSrcs, itRems, itCnt
Dim strSql, tableHtml, headLine, bodyHtml

id = RnValLng(Request.QueryString("id"))
If id <= 0 Then
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If

Set rsL = RnQ("SELECT title, tpl_id, colname, DATE_FORMAT(rdate, '%Y-%m-%d') AS rdateS FROM rundown WHERE id=" & id)
If rsL.EOF Then
    rsL.Close
    Set rsL = Nothing
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If
rdTitle = rsL("title") & ""
rdTplId = RnValLng(rsL("tpl_id"))
rdCol = rsL("colname") & ""
rdDateS = rsL("rdateS") & ""
rsL.Close
Set rsL = Nothing

' 模板解析：?tpl= 覆盖 → 单据 tpl_id → 首个模板 → 内置默认
Dim tplReq
tplReq = RnValLng(Request.QueryString("tpl"))
If tplReq > 0 Then rdTplId = tplReq
tplArr = RnTplById(rdTplId)
If Not IsArray(tplArr) Then
    Set rsL = RnQ("SELECT id FROM rundown_tpl ORDER BY id LIMIT 1")
    If Not rsL.EOF Then
        tplArr = RnTplById(CLng(rsL("id") & ""))
    End If
    rsL.Close
    Set rsL = Nothing
End If
If Not IsArray(tplArr) Then
    tplArr = Array(0, "默认模板", 0, "seq,colname,title,reporter,duration,source,remark", "{sitename} 播出串联单", "制作,审核", "内置默认形态（未找到可用模板）", 0, 0, "", "{type}{col}", 0, "", "")
End If

' 条目装载（含真 id：打印页快速编辑按 id 回写 rundown_item）
Dim edIds(), edIdsJson
ReDim edIds(199)
itCnt = 0
ReDim itIds(199)
ReDim itCols(199)
ReDim itTitles(199)
ReDim itReps(199)
ReDim itDurs(199)
ReDim itSrcs(199)
ReDim itRems(199)
strSql = "SELECT id, colname, title, reporter, duration, source, remark FROM rundown_item WHERE rundown_id=" & id
strSql = strSql & " ORDER BY sortno, id"
Set rsL = RnQ(strSql)
Do While Not rsL.EOF
    If itCnt > 199 Then Exit Do
    edIds(itCnt) = CLng(rsL("id") & "")
    itCols(itCnt) = rsL("colname") & ""
    ' 整单栏目继承：条目留空时回填本单栏目（打印/导出口径）
    If itCols(itCnt) = "" Then itCols(itCnt) = rdCol
    itTitles(itCnt) = rsL("title") & ""
    itReps(itCnt) = rsL("reporter") & ""
    itDurs(itCnt) = rsL("duration") & ""
    itSrcs(itCnt) = rsL("source") & ""
    itRems(itCnt) = rsL("remark") & ""
    itCnt = itCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' 条目字段数组打包为 RnRenderTable 形态（首位填真 id 供快速编辑回写；
' RnRenderTable/RnDurSum/RnTextExport 均不消费该位，兼容既有口径）
Dim rdItems(), packed, pi
ReDim rdItems(199)
For pi = 0 To itCnt - 1
    rdItems(pi) = Array(edIds(pi), pi + 1, 1, 0, itCols(pi), itTitles(pi), itReps(pi), itDurs(pi), itSrcs(pi), itRems(pi))
Next

' —— 快速编辑数据岛：ids 与条目行序一一对应；cols = 模板有效列键顺序
' （JS 按列序与 td 索引对应，seq 列只读）——
Dim edCols, edColArr, edColI, edIdsI
edCols = ""
edColArr = Split(tplArr(3) & "", ",")
For edColI = 0 To UBound(edColArr)
    If RnColLabel(Trim(edColArr(edColI))) <> "" Then
        If edCols <> "" Then edCols = edCols & ","
        edCols = edCols & """" & Trim(edColArr(edColI)) & """"
    End If
Next
edIdsJson = ""
For edIdsI = 0 To itCnt - 1
    If edIdsJson <> "" Then edIdsJson = edIdsJson & ","
    edIdsJson = edIdsJson & edIds(edIdsI)
Next

' 空白补记行：默认 8 行（播出单常规留白），?blank=N（0~20）可覆盖
Dim blankRaw
blankRaw = Trim(Request.QueryString("blank") & "")
If blankRaw = "" Then
    blankRows = 8
Else
    blankRows = RnValLng(blankRaw)
End If
If blankRows < 0 Then blankRows = 0
If blankRows > 20 Then blankRows = 20

Dim siteName, paperV, paperWord
siteName = SiteYamlValue("site.name", "融媒体稿件系统")
' XLSX 导出模板就绪状态（「下载 → XLSX 模板」入口；模板由模板与栏目管理页上传）
Dim xlsxReady, fsoP
Set fsoP = Server.CreateObject("G3FILES")
xlsxReady = fsoP.Exists("templates/rundown.xlsx")
Set fsoP = Nothing
' 纸张方向：tplArr(8) 0=横向 A4（默认）/ 1=纵向 A4
paperV = RnValLng(tplArr(8))
If paperV <> 1 Then paperV = 0
If paperV = 1 Then
    paperWord = "portrait"
Else
    paperWord = "landscape"
End If
' 【表头前缀开关】模板 headprefix=1 时表头 {title} 带前缀：串联单为整单、
' 无平台/类型，故仅 {col} 有值 → 【整单栏目】+本单标题（模板串中 {platform}/
' {type} 由 RnPrefixByPat 自动省去括号）；默认 0 仍为原单标题
hdTitle = rdTitle
If UBound(tplArr) >= 11 Then
    If tplArr(11) = 1 Then hdTitle = RnPrefixByPat(tplArr(10), "", "", rdCol) & rdTitle
End If
headLine = RnHeadText(tplArr(4), siteName, rdDateS, hdTitle)
tableHtml = RnRenderTable(tplArr, rdDateS, rdTitle, rdItems, itCnt, blankRows)
' 总时长（分/秒口径）：**仅当模板启用了 duration 列才输出**——未启用时长属性
' 的清单不应在打印页露出总时长；启用时不可识别的非空时长单独计数提示，不静默吞掉
Dim totSec, badDurCnt, durLine
durLine = ""
If RnColOn(tplArr, "duration") Then
    totSec = RnDurSum(rdItems, itCnt, badDurCnt)
    durLine = "　总时长：" & RnDurHuman(totSec)
    If badDurCnt > 0 Then
        durLine = durLine & "（另有 " & badDurCnt & " 条时长待核）"
    End If
End If
bodyHtml = "<h1 class=""rd-head"">" & RnHTM(headLine) & "</h1>"
bodyHtml = bodyHtml & "<p class=""rd-subline"">播出日期：" & RnHTM(rdDateS) & durLine & "</p>"
bodyHtml = bodyHtml & tableHtml

' 纯文本导出内容（模板 txthead/txtitem 令牌合成；「纯文本」浮层的复制/下载来源）
Dim txtBody
txtBody = RnTextExport(tplArr, siteName, rdDateS, rdTitle, rdCol, rdItems, itCnt)

' 模板切换下拉（全量模板；js/rundown_print.js 切换后带 tpl 参数重载）
Dim swIds(), swNames(), swCnt
swCnt = 0
ReDim swIds(19)
ReDim swNames(19)
Set rsL = RnQ("SELECT id, name FROM rundown_tpl ORDER BY id")
Do While Not rsL.EOF
    If swCnt > 19 Then Exit Do
    swIds(swCnt) = CLng(rsL("id") & "")
    swNames(swCnt) = rsL("name") & ""
    swCnt = swCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

RnRelease
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% ' 与 pagehead.asp 同款头部【内联】——预览页需保证配色/图标与主站一致，
   ' 但向已编译页面新增 include 可能因引擎 include 缓存不生效，故此处直接内联 %>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title><%=RnHTM(headLine)%></title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css?v=20261007">
<script src="js/ui.js?v=20261001"></script>
<script src="js/lucide-init.js?v=20261019"></script>
<script defer src="https://cdn.jsdelivr.net/npm/lucide@0.462.0/dist/umd/lucide.min.js"
  onerror="var s=document.createElement('script');s.defer=true;s.src='vendor/lucide/lucide.min.js';s.onload=window.__initLucide;document.head.appendChild(s);"></script>
<script>document.addEventListener('DOMContentLoaded', function () { if (window.__initLucide) window.__initLucide(); });</script>
<link rel="stylesheet" href="css/rundown.css?v=20261020">
<% ' 纸张方向由模板决定（横向/纵向 A4）。@page 必须**顶层**声明（paged media 专用，
   ' 无需也不能包在 @media print 里——包起来后 Chrome 打印预览不采纳 size，
   ' 仍按上次/默认纸张方向出图，实测表现为「屏幕预览撑满、打印却撑不满」）。
   ' 与审播单打印页（rundown_lib RnRenderDocFormHtml）保持同一范式 %>
<style>@page { size: A4 <%=paperWord%>; margin: 12mm; }</style>
</head>
<body class="rd-print-body">
  <% ' 工具栏（Bulma level 规范）：打印走浏览器原生；下载为 Word 兼容 doc %>
  <div class="rd-toolbar">
    <div class="level mb-0">
      <div class="level-left">
        <div class="level-item">
          <a class="button is-small is-light" href="rundown_edit.asp?id=<%=id%>"><span class="icon is-small"><i data-lucide="arrow-left"></i></span><span>返回编排</span></a>
          <span class="select is-small ml-2">
            <select id="tplSwitch" data-cur="<%=CLng(tplArr(0))%>" aria-label="切换模板">
<%
Dim si
If swCnt = 0 Then
%>
              <option value="0" selected><%=RnHTM(tplArr(1))%>（当前）</option>
<%
Else
    For si = 0 To swCnt - 1
%>
              <option value="<%=swIds(si)%>"<%If swIds(si) = CLng(tplArr(0)) Then%> selected<%End If%>><%=RnHTM(swNames(si))%></option>
<%
    Next
End If
%>
            </select>
          </span>
          <span class="help mb-0 ml-2" title="空白补记行默认 8 行，可在 URL 加 &amp;blank=N 调整（0–20）">表格与标头即打印形态</span>
        </div>
      </div>
      <div class="level-right">
        <div class="level-item">
          <div class="buttons mb-0">
            <% ' 快速编辑：条目单元格就地改（元数据快照，不经编排页）；保存走 Ajax 批量回写。
               ' 视觉分层：编辑=模式开关（激活蓝）、保存=唯一绿实底、打印=常驻主操作蓝 %>
            <button type="button" class="button is-small<%If itCnt > 0 Then%> is-light<%Else%> is-static<%End If%>" id="rdEditBtn"<%If itCnt = 0 Then%> disabled title="本单暂无条目"<%End If%>><span class="icon is-small"><i data-lucide="pen-line"></i></span><span>编辑</span></button>
            <button type="button" class="button is-small is-success is-hidden" id="rdSaveBtn"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存修改</span></button>
            <button type="button" class="button is-small" id="rdTxtBtn" title="复制/下载本单的纯文本版（格式由模板「纯文本导出」定义）"><span class="icon is-small"><i data-lucide="file-text"></i></span><span>纯文本</span></button>
            <% ' 导出方式：硬布局 doc（浏览器合成，原有） / XLSX 模板（管理页上传的空表逐格填充） %>
            <span class="select is-small mb-0" title="「下载」的生成方式">
              <select id="expFmt">
                <option value="doc" selected>硬布局 doc</option>
                <option value="xlsx"<%If Not xlsxReady Then%> disabled<%End If%>><%If xlsxReady Then%>XLSX 模板<%Else%>XLSX 模板（未上传）<%End If%></option>
              </select>
            </span>
            <button type="button" class="button is-small" id="rdDocBtn"><span class="icon is-small"><i data-lucide="file-down"></i></span><span>下载</span></button>
            <button type="button" class="button is-small is-link" id="rdPrintBtn"><span class="icon is-small"><i data-lucide="printer"></i></span><span>打印</span></button>
          </div>
        </div>
      </div>
    </div>
  </div>
  <section class="section rd-print-section">
    <div class="container">
      <div id="rdPrint" class="rd-print<%If paperV = 1 Then%> rd-portrait<%End If%>" data-paper="<%=paperV%>">
        <%=bodyHtml%>
      </div>
    </div>
  </section>
<% ' 纯文本导出浮层：内容已按模板令牌在服务端合成，复制/下载均在客户端完成 %>
<div class="modal" id="txtModal">
  <div class="modal-background" data-close-txt></div>
  <div class="modal-card ui-modal-sm">
    <header class="modal-card-head">
      <p class="modal-card-title">纯文本导出</p>
      <button type="button" class="delete" aria-label="关闭" data-close-txt></button>
    </header>
    <section class="modal-card-body">
      <textarea id="txtArea" class="textarea is-small" readonly rows="14" spellcheck="false"><%=Server.HTMLEncode(txtBody)%></textarea>
      <p class="help mt-2 mb-0">文本由模板「纯文本导出」令牌合成，可在「模板与栏目管理」中自定义格式。</p>
    </section>
    <footer class="modal-card-foot">
      <button type="button" class="button is-link" id="txtCopyBtn"><span class="icon is-small"><i data-lucide="clipboard-copy"></i></span><span>复制文本</span></button>
      <button type="button" class="button is-light" id="txtDlBtn"><span class="icon is-small"><i data-lucide="download"></i></span><span>下载 .txt</span></button>
      <% ' 纯文本 → Word：内容与上面 textarea 完全一致，仅换一种载体（保留换行、纸张随模板方向） %>
      <button type="button" class="button is-light" id="txtDocBtn"><span class="icon is-small"><i data-lucide="file-text"></i></span><span>下载为 Word</span></button>
    </footer>
  </div>
</div>
<% ' 快速编辑数据岛：ids 与条目行序一一对应，cols 为模板有效列键顺序（JS 按列序对位） %>
<script type="application/json" id="rdEdData">{"rd":<%=CLng(id)%>,"cols":[<%=edCols%>],"ids":[<%=edIdsJson%>]}</script>
<script src="js/rundown_print.js?v=20261102"></script>
</body>
</html>
