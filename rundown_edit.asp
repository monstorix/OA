<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_edit.asp — 串联单编排（基本信息 + 条目拣选/自拟/排序/批量保存）
' 条目两类：item_type 0=系统稿件（doc_id 关联，拣选带入标题/记者/来源）、
' 1=自拟条目（系统外新闻、转载等手工录入）。
' 批量保存以 rowOrder（服务端渲染顺序）为准逐行 UPDATE（g3 事务，回退逐行
' RnWrite）；排序交换走 (sortno,id) 双键邻位比较，规避同 sortno 死锁歧义。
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

Dim id, act, rsL, rsL2, rdTitle, rdDateS, rdTplId, rdRemark, rdCreator, rdCol
Dim itIds(), itCols(), itTitles(), itReps(), itDurs(), itSrcs(), itRems(), itTypes(), itDocIds()
Dim itCnt, strSql, okW, msg

id = RnValLng(Request.QueryString("id"))
If id <= 0 Then
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If

' 单据存在性（不存在回列表）
Set rsL = RnQ("SELECT title, tpl_id, remark, creator_name, colname, DATE_FORMAT(rdate, '%Y-%m-%d') AS rdateS FROM rundown WHERE id=" & id)
If rsL.EOF Then
    rsL.Close
    Set rsL = Nothing
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If
rdTitle = rsL("title") & ""
rdTplId = RnValLng(rsL("tpl_id"))
rdRemark = rsL("remark") & ""
rdCreator = rsL("creator_name") & ""
rdCol = rsL("colname") & ""
rdDateS = rsL("rdateS") & ""
rsL.Close
Set rsL = Nothing

act = Request.QueryString("act") & ""

' ================= 动作处理（渲染前；出口释放资源）=================

' —— 基本信息保存（POST）——
If act = "meta" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim mTitle, mTpl, mRem, mCol
    mTitle = Trim(Request.Form("title") & "")
    mTpl = RnValLng(Request.Form("tpl_id"))
    mRem = Trim(Request.Form("remark") & "")
    ' 整单栏目（条目留空即继承，无需逐条填写）
    mCol = Trim(Request.Form("colname") & "")
    If Len(mCol) > 50 Then mCol = Left(mCol, 50)
    If mTitle <> "" Then
        strSql = "UPDATE rundown SET title='" & RnSqlStr(mTitle) & "', tpl_id=" & mTpl
        strSql = strSql & ", remark='" & RnSqlStr(mRem) & "', colname='" & RnSqlStr(mCol) & "'"
        strSql = strSql & ", mod_time=NOW() WHERE id=" & id
        RnWrite strSql
        RnColRegister mCol
    End If
    RnRelease
    Response.Redirect "rundown_edit.asp?id=" & id & "&msg=saved"
    Response.End
End If

' —— 整单栏目一键应用到全部条目（GET 链接，显式动作，不经 confirm 之外的处理）——
If act = "appcol" Then
    If rdCol <> "" Then
        strSql = "UPDATE rundown_item SET colname='" & RnSqlStr(rdCol) & "' WHERE rundown_id=" & id
        RnWrite strSql
    End If
    RnRelease
    Response.Redirect "rundown_edit.asp?id=" & id & "&msg=appcol"
    Response.End
End If

' —— 新增条目：POST=带字段表单；GET blank=1=空白行（行内补录，Project-Board 式）——
If act = "itemadd" Then
    Dim aCol, aTitle, aRep, aDur, aSrc, aRem, ns
    aCol = Trim(Request.Form("colname") & "")
    aTitle = Trim(Request.Form("title") & "")
    aRep = Trim(Request.Form("reporter") & "")
    aDur = Trim(Request.Form("duration") & "")
    aSrc = Trim(Request.Form("source") & "")
    aRem = Trim(Request.Form("remark") & "")
    If Request.QueryString("blank") = "1" Then
        aTitle = "（未命名）"
    End If
    aDur = RnDurNorm(aDur)
    If aTitle <> "" Then
        Set rsL = RnQ("SELECT COALESCE(MAX(sortno), 0) + 1 AS ns FROM rundown_item WHERE rundown_id=" & id)
        ns = RnValLng(rsL("ns"))
        rsL.Close
        Set rsL = Nothing
        strSql = "INSERT INTO rundown_item (rundown_id, sortno, item_type, colname, title, reporter, duration, source, remark) VALUES ("
        strSql = strSql & id & ", " & ns & ", 1, '" & RnSqlStr(aCol) & "', '" & RnSqlStr(aTitle)
        strSql = strSql & "', '" & RnSqlStr(aRep) & "', '" & RnSqlStr(aDur) & "', '" & RnSqlStr(aSrc) & "', '" & RnSqlStr(aRem) & "')"
        RnWrite strSql
        RnColRegister aCol
    End If
    RnRelease
    Response.Redirect "rundown_edit.asp?id=" & id
    Response.End
End If

' —— 拣选系统稿件（GET 链接）：校验存在性后带入标题/记者/来源；标题按模板前缀合成 ——
If act = "adddoc" Then
    Dim pDocId, ns2, pfTitle, pfRep, pfTypeNum, pfTpl, pfTypeTag, pfColTags, pSrc, dupCnt, rsDup
    Dim ajaxAdd, rsCR, crBuf
    ' ajax=1：拣稿浮窗内「加入」用 fetch 调用，返回 JSON 而不整页跳转——
    ' 浮窗保持打开，可连续添加多条（原先每加一条即关闭并重载，无法沉浸式操作）
    ajaxAdd = False
    If Trim(Request.QueryString("ajax") & "") = "1" Then ajaxAdd = True
    pDocId = RnValLng(Request.QueryString("doc_id"))
    If pDocId > 0 Then
        pfTitle = ""
        pfRep = ""
        pfTypeNum = 0
        Set rsL = RnQ("SELECT d.DocTitle, u.username AS rname, d.type+0 AS typeNum FROM doc d LEFT JOIN oauser u ON u.id = d.Reporter WHERE d.id=" & pDocId)
        If Not rsL.EOF Then
            pfTitle = rsL("DocTitle") & ""
            pfRep = rsL("rname") & ""
            pfTypeNum = CLng(rsL("typeNum") & "")
        End If
        rsL.Close
        Set rsL = Nothing
        ' —— 合作记者并入「记者」列（原先只带主记者，表格里看不到合作者）——
        ' 条件与稿件库/审播单同口径：绑定表中除主记者外的其余记者（顿号连接）；
        ' 主记者为空（历史数据/未指派）时把绑定记者全部带入，避免记者列留空
        If ScoreReady() Then
            crBuf = ""
            Set rsCR = RnQ("SELECT u.username AS rname FROM doc_reporters dr" & _
                           " INNER JOIN oauser u ON u.id = dr.user_id" & _
                           " INNER JOIN doc d ON d.id = dr.doc_id" & _
                           " WHERE dr.doc_id=" & pDocId & " AND (d.Reporter IS NULL OR dr.user_id <> d.Reporter)" & _
                           " ORDER BY dr.user_id")
            Do While Not rsCR.EOF
                If crBuf <> "" Then crBuf = crBuf & "、"
                crBuf = crBuf & (rsCR("rname") & "")
                rsCR.MoveNext
            Loop
            rsCR.Close
            Set rsCR = Nothing
            If crBuf <> "" Then
                If pfRep = "" Then
                    pfRep = crBuf
                Else
                    pfRep = pfRep & "、" & crBuf
                End If
            End If
        End If
        If pfTitle <> "" Then
            ' 【去重】同稿已在单中则不插入——重复加入会各带一份前缀形成重复条目。
            ' 跳过并回带 msg=dup 由编排页提示（AJAX 时返回 dup:true 由浮窗就地标记）；
            ' 不改动既有条目（幂等，可反复点「加入」）
            dupCnt = 0
            Set rsDup = RnQ("SELECT COUNT(*) AS cnt FROM rundown_item WHERE rundown_id=" & id & " AND doc_id=" & pDocId)
            If Not rsDup.EOF Then dupCnt = RnValLng(rsDup("cnt"))
            rsDup.Close
            Set rsDup = Nothing
            If dupCnt > 0 Then
                RnRelease
                If ajaxAdd Then
                    Response.ContentType = "application/json"
                    Response.Charset = "utf-8"
                    Response.Write "{""ok"":true,""dup"":true}"
                    Response.End
                End If
                Response.Redirect "rundown_edit.asp?id=" & id & "&msg=dup"
                Response.End
            End If
            Set rsL = RnQ("SELECT COALESCE(MAX(sortno), 0) + 1 AS ns FROM rundown_item WHERE rundown_id=" & id)
            ns2 = RnValLng(rsL("ns"))
            rsL.Close
            Set rsL = Nothing
            If pfTypeNum = 1 Then
                pSrc = "新媒体"
            Else
                pSrc = "标准"
            End If
            ' 标题前缀：按本单模板的 titleprefix 令牌合成（{platform}{type}{col}），
            ' 拣稿时快照落库——打印/导出/编辑页天然一致；标签分类缺失时自动略去对应括号
            pfTpl = RnTplById(rdTplId)
            If IsArray(pfTpl) Then
                RnDocTags pDocId, pfTypeTag, pfColTags
                pfTitle = RnTitlePrefix(pfTpl, RnPlatName(pfTypeNum), pfTypeTag, pfColTags) & pfTitle
            End If
            strSql = "INSERT INTO rundown_item (rundown_id, sortno, item_type, doc_id, title, reporter, source) VALUES ("
            strSql = strSql & id & ", " & ns2 & ", 0, " & pDocId & ", '" & RnSqlStr(pfTitle)
            strSql = strSql & "', '" & RnSqlStr(pfRep) & "', '" & pSrc & "')"
            RnWrite strSql
        End If
    End If
    RnRelease
    If ajaxAdd Then
        ' 浮窗就地标记「已在单中」即可，无需返回条目 id（关闭浮窗时按新增数决定是否重载）
        Response.ContentType = "application/json"
        Response.Charset = "utf-8"
        Response.Write "{""ok"":true,""dup"":false,""doc"":" & pDocId & "}"
        Response.End
    End If
    Response.Redirect "rundown_edit.asp?id=" & id
    Response.End
End If

' —— 删除条目（GET 链接）——
If act = "itemdel" Then
    Dim dIid
    dIid = RnValLng(Request.QueryString("iid"))
    If dIid > 0 Then
        RnWrite "DELETE FROM rundown_item WHERE id=" & dIid & " AND rundown_id=" & id
    End If
    RnRelease
    Response.Redirect "rundown_edit.asp?id=" & id
    Response.End
End If

' —— 条目上移/下移（GET 链接）：(sortno,id) 双键定位邻位并互换 ——
' ajax=1：表格内的排序按钮用 fetch 调用，成功后不整页重载（DOM 已就地交换），
' 失败/到边界时返回 JSON 由前端回滚并提示
If act = "move" Then
    Dim mvIid, mvDir, mvSort, nbId, nbSort, mvOk, ajaxMv
    mvOk = False
    ajaxMv = False
    If Trim(Request.QueryString("ajax") & "") = "1" Then ajaxMv = True
    mvIid = RnValLng(Request.QueryString("iid"))
    mvDir = Request.QueryString("dir") & ""
    If mvIid > 0 And (mvDir = "up" Or mvDir = "down") Then
        Set rsL = RnQ("SELECT sortno FROM rundown_item WHERE id=" & mvIid & " AND rundown_id=" & id)
        If Not rsL.EOF Then
            mvSort = RnValLng(rsL("sortno"))
            rsL.Close
            Set rsL = Nothing
            If mvDir = "up" Then
                strSql = "SELECT id, sortno FROM rundown_item WHERE rundown_id=" & id
                strSql = strSql & " AND (sortno < " & mvSort & " OR (sortno = " & mvSort & " AND id < " & mvIid & "))"
                strSql = strSql & " ORDER BY sortno DESC, id DESC LIMIT 1"
            Else
                strSql = "SELECT id, sortno FROM rundown_item WHERE rundown_id=" & id
                strSql = strSql & " AND (sortno > " & mvSort & " OR (sortno = " & mvSort & " AND id > " & mvIid & "))"
                strSql = strSql & " ORDER BY sortno ASC, id ASC LIMIT 1"
            End If
            Set rsL = RnQ(strSql)
            If Not rsL.EOF Then
                nbId = CLng(rsL("id") & "")
                nbSort = RnValLng(rsL("sortno"))
                rsL.Close
                Set rsL = Nothing
                RnWrite "UPDATE rundown_item SET sortno=" & nbSort & " WHERE id=" & mvIid
                RnWrite "UPDATE rundown_item SET sortno=" & mvSort & " WHERE id=" & nbId
                mvOk = True
            Else
                rsL.Close
                Set rsL = Nothing
            End If
        Else
            rsL.Close
            Set rsL = Nothing
        End If
    End If
    RnRelease
    If ajaxMv Then
        Response.ContentType = "application/json"
        Response.Charset = "utf-8"
        If mvOk Then
            Response.Write "{""ok"":true}"
        Else
            Response.Write "{""ok"":false,""msg"":""已到边界或条目不存在""}"
        End If
        Response.End
    End If
    Response.Redirect "rundown_edit.asp?id=" & id
    Response.End
End If

' —— 批量保存（POST）：rowOrder 顺序即渲染顺序，逐行 UPDATE 字段与序号 ——
If act = "saveall" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim rowOrder, ordParts, oi, oiId, oiIdx, oiCol, oiTitle, oiRep, oiDur, oiSrc, oiRem
    Dim useTx, txW, saveFail
    rowOrder = Trim(Request.Form("rowOrder") & "")
    ordParts = Split(rowOrder, ",")
    useTx = False
    saveFail = False
    If g3Ready Then
        On Error Resume Next
        Err.Clear
        Set txW = g3.Begin()
        If Not IsEmpty(txW) Then useTx = True
        Err.Clear
        On Error GoTo 0
    End If
    oiIdx = 0
    On Error Resume Next
    For oi = 0 To UBound(ordParts)
        oiId = RnValLng(ordParts(oi))
        If oiId > 0 Then
            oiIdx = oiIdx + 1
            oiCol = Trim(Request.Form("rn_" & oiId & "_col") & "")
            oiTitle = Trim(Request.Form("rn_" & oiId & "_title") & "")
            oiRep = Trim(Request.Form("rn_" & oiId & "_rep") & "")
            oiDur = Trim(Request.Form("rn_" & oiId & "_dur") & "")
            oiSrc = Trim(Request.Form("rn_" & oiId & "_src") & "")
            oiRem = Trim(Request.Form("rn_" & oiId & "_rem") & "")
            If oiTitle = "" Then oiTitle = "（未命名）"
            oiDur = RnDurNorm(oiDur)   ' 时长入库统一 m:ss（兼容 1分30秒/90/0130 等写法）
            RnColRegister oiCol
            If useTx Then
                txW.Exec "UPDATE rundown_item SET colname=?, title=?, reporter=?, duration=?, source=?, remark=?, sortno=? WHERE id=? AND rundown_id=?", oiCol, oiTitle, oiRep, oiDur, oiSrc, oiRem, oiIdx, oiId, id
                If Err.Number <> 0 Then
                    Err.Clear
                    saveFail = True
                End If
            Else
                strSql = "UPDATE rundown_item SET colname='" & RnSqlStr(oiCol) & "', title='" & RnSqlStr(oiTitle) & "', reporter='" & RnSqlStr(oiRep)
                strSql = strSql & "', duration='" & RnSqlStr(oiDur) & "', source='" & RnSqlStr(oiSrc) & "', remark='" & RnSqlStr(oiRem)
                strSql = strSql & "', sortno=" & oiIdx & " WHERE id=" & oiId & " AND rundown_id=" & id
                If Not RnWrite(strSql) Then saveFail = True
            End If
        End If
    Next
    If useTx Then
        ' 任一行失败整体回滚（绝不提交半截保存）
        If saveFail Then
            Err.Clear
            txW.Rollback
        Else
            txW.Commit
        End If
        Set txW = Nothing
    End If
    Err.Clear
    On Error GoTo 0
    RnWrite "UPDATE rundown SET mod_time=NOW() WHERE id=" & id
    RnRelease
    Response.Redirect "rundown_edit.asp?id=" & id & "&msg=saved"
    Response.End
End If

' ================= 条目装载（渲染用）=================
itCnt = 0
ReDim itIds(199)
ReDim itCols(199)
ReDim itTitles(199)
ReDim itReps(199)
ReDim itDurs(199)
ReDim itSrcs(199)
ReDim itRems(199)
ReDim itTypes(199)
ReDim itDocIds(199)
strSql = "SELECT id, sortno, item_type+0 AS typeNum, doc_id, colname, title, reporter, duration, source, remark"
strSql = strSql & " FROM rundown_item WHERE rundown_id=" & id
strSql = strSql & " ORDER BY sortno, id"
Set rsL = RnQ(strSql)
Do While Not rsL.EOF
    If itCnt > 199 Then Exit Do
    itIds(itCnt) = CLng(rsL("id") & "")
    itTypes(itCnt) = CLng(rsL("typeNum") & "")
    itDocIds(itCnt) = rsL("doc_id") & ""
    itCols(itCnt) = rsL("colname") & ""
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

' rowOrder（服务端渲染顺序）随表单提交，批量保存按此序写 sortno
Dim rowOrderOut, ri
rowOrderOut = ""
For ri = 0 To itCnt - 1
    If rowOrderOut <> "" Then rowOrderOut = rowOrderOut & ","
    rowOrderOut = rowOrderOut & itIds(ri)
Next

' 合计时长（服务端初值，页面加载后由 js/rundown_edit.js 实时重算）
Dim totSecE, badDurE, ei, secE
totSecE = 0
badDurE = 0
For ei = 0 To itCnt - 1
    secE = RnDurSec(itDurs(ei))
    If secE < 0 Then
        badDurE = badDurE + 1
    Else
        totSecE = totSecE + secE
    End If
Next

' 模板下拉选项
Dim tplIds2, tplNames2, tplScopes2, tplCnt2
tplCnt2 = 0
ReDim tplIds2(19)
ReDim tplNames2(19)
ReDim tplScopes2(19)
Set rsL = RnQ("SELECT id, name, scope+0 AS scopeNum FROM rundown_tpl ORDER BY id")
Do While Not rsL.EOF
    If tplCnt2 > 19 Then Exit Do
    tplIds2(tplCnt2) = CLng(rsL("id") & "")
    tplNames2(tplCnt2) = rsL("name") & ""
    tplScopes2(tplCnt2) = CLng(rsL("scopeNum") & "")
    tplCnt2 = tplCnt2 + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' —— 字段同步：编单可编辑字段 = 该单所配模板的启用列 ——
' 解析链与打印/导出完全一致（单据 tpl_id → 首个模板 → 内置全列），
' 未启用列以 hidden 回传原值：模板只决定展示/打印形态，切换模板不丢数据。
Dim tplArrE, colOn, edKeys, ekIdx, ek, tplCsvParts, tpI, nEditCols
edKeys = Array("colname", "title", "reporter", "duration", "source", "remark")
tplArrE = RnTplById(rdTplId)
If Not IsArray(tplArrE) Then
    If tplCnt2 > 0 Then
        tplArrE = RnTplById(tplIds2(0))
    End If
End If
If Not IsArray(tplArrE) Then
    tplArrE = Array(0, "默认模板", 0, "seq,colname,title,reporter,duration,source,remark", "", "", "", 0, 0, "")
End If
Set colOn = Server.CreateObject("Scripting.Dictionary")
tplCsvParts = Split(tplArrE(3) & "", ",")
For tpI = 0 To UBound(tplCsvParts)
    If RnColLabel(Trim(tplCsvParts(tpI))) <> "" Then colOn(Trim(tplCsvParts(tpI))) = True
Next
nEditCols = 0
For ekIdx = 0 To UBound(edKeys)
    If colOn.Exists(edKeys(ekIdx)) Then nEditCols = nEditCols + 1
Next

msg = Request.QueryString("msg") & ""

' 栏目字典（datalist 输入建议；保存时新栏目自动登记，见 RnColRegister）
Dim colCsv
colCsv = RnColNamesCsv()
RnRelease
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "编排串联单" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/rundown.css?v=20261016">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <a class="button is-small is-light" href="rundown.asp?rd=<%=Server.URLEncode(rdDateS)%>" aria-label="返回串联单列表" title="返回串联单列表">
        <span class="icon is-small"><i data-lucide="arrow-left"></i></span>
      </a>
      <h1 class="title is-4">编排串联单</h1>
      <span class="page-head-sub"><%=RnHTM(rdDateS)%> · 创建人 <%=RnHTM(rdCreator)%></span>
      <div class="page-head-actions">
        <% ' 与列表页行内按钮同款「打印 / 导出」：同一入口（打印视图含 打印 / doc / 纯文本 三出口） %>
        <a class="button is-small is-light" href="rundown_print.asp?id=<%=id%>" target="_blank" title="打印、下载 doc 与纯文本导出"><span class="icon is-small"><i data-lucide="printer"></i></span><span>打印 / 导出</span></a>
      </div>
    </div>
<%If msg = "saved" Then%>
    <div class="notification is-success is-light py-2">已保存。</div>
<%ElseIf msg = "appcol" Then%>
    <div class="notification is-success is-light py-2">已把整单栏目应用到全部条目。</div>
<%ElseIf msg = "dup" Then%>
    <div class="notification is-warning is-light py-2">该稿件已在单中，已跳过重复加入（同一稿件在单内只保留一条）。</div>
<%End If%>

    <% ' 基本信息：与下方拣选表格统一——同样的小尺寸控件 + 逐项可见标注（label）；
       ' 表头行也与条目表同构（左标题 / 右操作按钮），两块的视觉语言一致 %>
    <div class="box mb-3">
      <div class="level mb-2">
        <div class="level-left">
          <div class="level-item"><h2 class="title is-6 mb-0">基本信息</h2></div>
        </div>
        <div class="level-right">
          <div class="level-item">
            <div class="buttons mb-0">
              <button type="submit" form="rdMetaForm" class="button is-small is-link">
                <span class="icon is-small"><i data-lucide="save"></i></span><span>保存信息</span>
              </button>
<%If rdCol <> "" Then%>
              <a class="button is-small" href="rundown_edit.asp?id=<%=id%>&amp;act=appcol" data-confirm="确定将本单栏目「<%=RnHTM(rdCol)%>」覆盖到全部条目吗？" title="把整单栏目写入每条条目（覆盖各条目已填栏目）">
                <span class="icon is-small"><i data-lucide="copy"></i></span><span>应用到全部条目</span>
              </a>
<%End If%>
            </div>
          </div>
        </div>
      </div>
      <form method="post" action="rundown_edit.asp?id=<%=id%>&amp;act=meta" id="rdMetaForm">
        <div class="rd-meta">
          <div class="rd-meta-item is-wide">
            <label class="label is-small mb-0" for="rdMetaTitle">标题（必填）</label>
            <input class="input is-small" id="rdMetaTitle" type="text" name="title" maxlength="100" value="<%=RnHTM(rdTitle)%>" required title="单据标题，出现在打印件抬头与列表">
          </div>
        </div>
        <div class="rd-meta">
          <div class="rd-meta-item is-mid">
            <label class="label is-small mb-0" for="rdMetaTpl">打印模板</label>
            <span class="select is-small">
              <select id="rdMetaTpl" name="tpl_id" title="决定条目的可编辑字段与打印形态；切换后保存即生效（隐藏字段数据原样保留）">
<%
Dim ti2
For ti2 = 0 To tplCnt2 - 1
%>
                <option value="<%=tplIds2(ti2)%>"<%If tplIds2(ti2) = rdTplId Then%> selected<%End If%>><%=RnHTM(tplNames2(ti2))%>（<%=RnScopeName(tplScopes2(ti2))%>）</option>
<%
Next
If tplCnt2 = 0 Then
%>
                <option value="0">（暂无模板）</option>
<%End If%>
              </select>
            </span>
          </div>
          <div class="rd-meta-item is-mid">
            <label class="label is-small mb-0" for="rdMetaCol">整单栏目</label>
            <input class="input is-small" id="rdMetaCol" type="text" name="colname" list="colList" maxlength="50" value="<%=RnHTM(rdCol)%>" placeholder="如：那坡新闻" title="同一播出单通常同属一个栏目；条目留空即继承本栏目">
          </div>
          <div class="rd-meta-item is-grow">
            <label class="label is-small mb-0" for="rdMetaRemark">备注（选填）</label>
            <input class="input is-small" id="rdMetaRemark" type="text" name="remark" maxlength="255" value="<%=RnHTM(rdRemark)%>" placeholder="内部说明，不打印" title="仅内部参考，不进入打印件">
          </div>
        </div>
        <p class="help mt-2 mb-0">栏目为整单属性（条目留空即继承，个别条目可单独覆盖）；切换打印模板后需点「保存信息」生效。</p>
      </form>
    </div>

    <% ' 条目编排大表：一行一条目，批量保存一次写回（含顺序） %>
    <form method="post" action="rundown_edit.asp?id=<%=id%>&amp;act=saveall" id="rdItemsForm">
      <input type="hidden" name="rowOrder" value="<%=RnHTM(rowOrderOut)%>">
      <div class="box mb-3">
        <div class="level mb-2">
          <div class="level-left">
            <div class="level-item">
              <h2 class="title is-6 mb-0">播出条目（<%=itCnt%>）</h2>
<%If colOn.Exists("duration") Then%>
              <span class="tag is-light ml-2" id="rdTotal" title="全部条目时长合计">合计 <%=RnDurHuman(totSecE)%><%If badDurE > 0 Then%>（<%=badDurE%> 条待核）<%End If%></span>
<%End If%>
              <span class="tag is-light is-small ml-2" title="字段由所配模板的启用列决定">模板：<%=RnHTM(tplArrE(1))%>（<%=nEditCols%> 项可编辑）</span>
            </div>
          </div>
          <div class="level-right">
            <div class="level-item">
              <div class="buttons mb-0">
                <button type="button" class="button is-small" id="pickOpenBtn">
                  <span class="icon is-small"><i data-lucide="file-search"></i></span><span>从稿件库拣选</span>
                </button>
                <a class="button is-small" href="rundown_edit.asp?id=<%=id%>&amp;act=itemadd&amp;blank=1">
                  <span class="icon is-small"><i data-lucide="plus"></i></span><span>空白条目</span>
                </a>
                <button type="submit" class="button is-small is-link"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存全部条目</span></button>
              </div>
            </div>
          </div>
        </div>
        <% ' 操作说明按**当前实现**逐条核对：
           '   · 「加入」（拣稿）与「调序」已改为异步（fetch + 就地更新）——不刷新页面、不会丢改动；
           '   · 「空白条目 / 删除 / 应用到全部条目」仍是整页跳转——会丢弃表格内未保存的行内改动；
           '   · 合计标签在标题右侧（非右上角）。措辞须点明丢失范围，避免误以为每次添加都要先保存 %>
        <p class="help mt-0 mb-2">表格内直接编辑，改完点「保存全部条目」一次写回。字段随所配打印模板的启用列显示（在「模板与栏目管理」中调整）<%If colOn.Exists("duration") Then%>；时长支持 <code>1:30</code>／<code>1分30秒</code>／<code>90</code> 等写法，保存时自动换算为 <code>m:ss</code>，标题旁实时合计<%End If%>。</p>
        <p class="help mt-0 mb-2 has-text-grey"><span class="icon is-small"><i data-lucide="info"></i></span><span><b>「加入」（拣稿）与「调序」是异步操作</b>：不刷新页面、不会丢失行内改动。「空白条目 / 删除 / 应用到全部条目」会整页刷新——<b>仅表格内已改动但尚未保存的内容会被丢弃</b>（已保存的条目不受影响），有改动请先点「保存全部条目」。</span></p>
        <div class="table-container rd-items-box">
        <table class="table is-fullwidth is-narrow rd-items">
        <thead>
        <tr>
          <th>#</th>
<%For ekIdx = 0 To UBound(edKeys)%><%If colOn.Exists(edKeys(ekIdx)) Then%><th><%=RnColLabel(edKeys(ekIdx))%></th><%End If%><%Next%>
          <th></th>
        </tr>
        </thead>
        <tbody>
<%
Dim ri2
For ri2 = 0 To itCnt - 1
%>
        <% ' data-iid：排序时 JS 就地交换行并重建 rowOrder 隐藏域（保存全部条目按新序写回） %>
        <tr class="rd-item" data-iid="<%=itIds(ri2)%>">
          <td class="td-nowrap rd-seq"><%=ri2 + 1%></td>
<%
For ekIdx = 0 To UBound(edKeys)
    ek = edKeys(ekIdx)
    If colOn.Exists(ek) Then
        Select Case ek
            Case "colname"
%>
          <td><input class="input is-small rd-in" type="text" list="colList" name="rn_<%=itIds(ri2)%>_col" maxlength="50" value="<%=RnHTM(itCols(ri2))%>"<%If rdCol <> "" Then%> placeholder="继承：<%=RnHTM(rdCol)%>" title="留空即继承整单栏目「<%=RnHTM(rdCol)%>」"<%End If%>></td>
<%
            Case "title"
%>
          <td><input class="input is-small rd-in" type="text" name="rn_<%=itIds(ri2)%>_title" maxlength="200" value="<%=RnHTM(itTitles(ri2))%>"<%If itTypes(ri2) = 0 Then%> readonly<%End If%> title="拣稿带入的标题（含模板前缀）不可改；自拟条目可直接编辑"></td>
<%
            Case "reporter"
%>
          <td><input class="input is-small rd-in" type="text" name="rn_<%=itIds(ri2)%>_rep" maxlength="100" value="<%=RnHTM(itReps(ri2))%>" placeholder="记者/编辑" title="拣稿时带入稿件记者，可改；空白条目请手填"></td>
<%
            Case "duration"
%>
          <td><input class="input is-small rd-in rd-dur<%If RnDurSec(itDurs(ri2)) < 0 Then%> rd-dur-bad<%End If%>" type="text" name="rn_<%=itIds(ri2)%>_dur" maxlength="20" value="<%=RnHTM(itDurs(ri2))%>" placeholder="如 1:30" title="支持 1:30 / 1分30秒 / 90 等写法，自动换算为 m:ss"></td>
<%
            Case "source"
%>
          <td><input class="input is-small rd-in" type="text" name="rn_<%=itIds(ri2)%>_src" maxlength="100" value="<%=RnHTM(itSrcs(ri2))%>" placeholder="标准 / 新媒体" title="拣稿时按稿件类型自动带入（标准／新媒体），可改"></td>
<%
            Case "remark"
%>
          <td><input class="input is-small rd-in" type="text" name="rn_<%=itIds(ri2)%>_rem" maxlength="255" value="<%=RnHTM(itRems(ri2))%>"></td>
<%
        End Select
    End If
Next
%>
          <td class="td-nowrap td-actions">
            <% ' 排序按钮：JS 拦截后就地交换 DOM + fetch 落库（不整页重载）；
               ' href 保留为无脚本/失败时的回退 %>
            <a class="button is-small is-light rd-mv" data-noload data-iid="<%=itIds(ri2)%>" data-dir="up" href="rundown_edit.asp?id=<%=id%>&amp;act=move&amp;iid=<%=itIds(ri2)%>&amp;dir=up" aria-label="上移" title="上移"><span class="icon is-small"><i data-lucide="arrow-up"></i></span></a>
            <a class="button is-small is-light rd-mv" data-noload data-iid="<%=itIds(ri2)%>" data-dir="down" href="rundown_edit.asp?id=<%=id%>&amp;act=move&amp;iid=<%=itIds(ri2)%>&amp;dir=down" aria-label="下移" title="下移"><span class="icon is-small"><i data-lucide="arrow-down"></i></span></a>
            <a class="button is-small is-danger is-light" href="rundown_edit.asp?id=<%=id%>&amp;act=itemdel&amp;iid=<%=itIds(ri2)%>" data-confirm="确定删除该条目吗？" data-danger aria-label="删除" title="删除"><span class="icon is-small"><i data-lucide="x"></i></span></a>
            <% ' 未启用列以 hidden 原值回传：模板只决定展示/打印形态，保存不丢数据 %>
<%
For ekIdx = 0 To UBound(edKeys)
    ek = edKeys(ekIdx)
    If Not colOn.Exists(ek) Then
        Select Case ek
            Case "colname"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_col" value="<%=RnHTM(itCols(ri2))%>"><%
            Case "title"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_title" value="<%=RnHTM(itTitles(ri2))%>"><%
            Case "reporter"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_rep" value="<%=RnHTM(itReps(ri2))%>"><%
            Case "duration"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_dur" value="<%=RnHTM(itDurs(ri2))%>"><%
            Case "source"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_src" value="<%=RnHTM(itSrcs(ri2))%>"><%
            Case "remark"
%><input type="hidden" name="rn_<%=itIds(ri2)%>_rem" value="<%=RnHTM(itRems(ri2))%>"><%
        End Select
    End If
Next
%>
          </td>
        </tr>
<%
Next
If itCnt = 0 Then
%>
        <tr><td colspan="<%=nEditCols + 2%>" class="has-text-centered has-text-grey">暂无条目：点「从稿件库拣选」加入系统稿件，或「空白条目」后行内录入。</td></tr>
<%End If%>
        </tbody>
        </table>
        </div>
      </div>
    </form>
    <% ' 栏目输入建议（datalist；字典由「模板与栏目管理」维护 + 保存自动收录） %>
    <datalist id="colList">
<%
Dim colPairs, cpi
If colCsv <> "" Then
    colPairs = Split(colCsv, ",")
    For cpi = 0 To UBound(colPairs)
%>
      <option value="<%=RnHTM(colPairs(cpi))%>">
<%
    Next
End If
%>
    </datalist>
  </div>
</section>

<% ' 稿件拣选弹窗（js/rundown_edit.js 唤起与搜索）：点「加入」走 fetch 写入，
    ' 浮窗不关闭、可就地连续添加；关闭（完成）时若有新增才重载表格 %>
<div class="modal" id="pickModal">
  <div class="modal-background" data-close-pick></div>
  <div class="modal-card ui-modal-sm rd-pick-modal">
    <header class="modal-card-head">
      <p class="modal-card-title">从稿件库拣选</p>
      <button type="button" class="delete" aria-label="关闭" data-close-pick></button>
    </header>
    <% ' 搜索区与底部按钮回归小尺寸（与页面其它控件同尺度）：只把「列表空间」放大，
       ' 避免笔记本屏幕上顶栏/底栏占位过多显得挤压 %>
    <section class="modal-card-body rd-pick-body">
      <div class="field has-addons mb-2">
        <div class="control is-expanded">
          <input class="input is-small" type="text" id="pickKw" placeholder="标题关键字（留空＝最新稿件）" autocomplete="off">
        </div>
        <div class="control">
          <span class="select is-small">
            <select id="pickType" aria-label="稿件类型">
              <option value="">全部类型</option>
              <option value="0">标准</option>
              <option value="1">新媒</option>
            </select>
          </span>
        </div>
        <div class="control">
          <button type="button" class="button is-small is-link" id="pickBtn"><span class="icon is-small"><i data-lucide="search"></i></span><span>搜索</span></button>
        </div>
      </div>
      <div id="pickList" class="rd-pick-list">
        <% ' 与 rundown_edit act=adddoc 的实际行为一致：带入标题（含模板前缀）/记者（含合作记者）/来源；
           ' 不含时长与备注；同稿去重；「加入」为异步写入，浮窗保持打开 %>
        <p class="help mb-0">按标题关键字搜索稿件库（可限定类型），点「加入」写入条目：带入<b>标题（含所选模板的标题前缀）</b>、记者（含合作记者）、来源（标准／新媒），时长与备注留空待填；同一稿件在单内只保留一条，「已在单中」表示已加入。点「加入」不会关闭本窗；关闭时若表格有未保存改动会先提示。</p>
      </div>
    </section>
    <footer class="modal-card-foot rd-pick-foot">
      <span class="rd-pick-count" id="pickAdded">本次已加入 0 条</span>
      <span class="buttons mb-0 ml-auto">
        <button type="button" class="button is-small is-link" id="pickDone" data-close-pick>完成（刷新表格）</button>
      </span>
    </footer>
  </div>
</div>

<!--#include file="pagefoot.asp"-->
<script src="js/rundown_edit.js?v=20261002"></script>
</body>
</html>

