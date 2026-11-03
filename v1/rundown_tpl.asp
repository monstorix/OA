<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_tpl.asp — 播出表格模板与栏目字典管理
' 布局：模板列表（编辑走弹窗，data-* 预填）+ 栏目管理（编排页 datalist
' 建议；保存条目时新栏目自动收录）。模板要素：名称、适用范围、列组合
' （固定键白名单）、表头标题（{sitename} {date} {title} 占位）、手签行
' （CSV）、签名形态（0 下划线 / 1 表格）、备注。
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

Dim act, rsL, msg, strSql
Dim colKeys, colKeyArr

colKeys = "seq,colname,title,reporter,duration,source,remark"
colKeyArr = Split(colKeys, ",")
act = Request.QueryString("act") & ""

' —— 模板保存（POST，弹窗表单提交）——
If act = "save" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim sId, sName, sScope, sCols, sHead, sSign, sRem, sStyle, sPaper, sDef, sPfx, sColList, c, sHp, sTxtHead, sTxtItem
    sId = RnValLng(Request.Form("id"))
    sName = Trim(Request.Form("name") & "")
    sScope = RnValLng(Request.Form("scope"))
    If sScope < 0 Or sScope > 2 Then sScope = 0
    sHead = Trim(Request.Form("headtext") & "")
    sSign = Trim(Request.Form("signline") & "")
    sStyle = RnValLng(Request.Form("signstyle"))
    If sStyle <> 1 Then sStyle = 0
    sPaper = RnValLng(Request.Form("paper"))
    If sPaper <> 1 Then sPaper = 0
    ' 默认栏目：新建串联单时预填（整单栏目，条目留空继承）
    sDef = Trim(Request.Form("defcol") & "")
    If Len(sDef) > 50 Then sDef = Left(sDef, 50)
    ' 标题前缀令牌（拣稿入单时合成）：{platform} 平台 / {type} 类型标签 / {col} 专栏标签
    sPfx = Trim(Request.Form("titleprefix") & "")
    If Len(sPfx) > 60 Then sPfx = Left(sPfx, 60)
    ' 表头 {title} 是否带前缀（0/1）：1=打印/导出单据表头也用带前缀标题
    sHp = RnValLng(Request.Form("headprefix"))
    If sHp <> 1 Then sHp = 0
    ' 纯文本导出格式（留空＝内置默认：开头 {sitename}{colname}（{date}），时长{duration}…／条目 {seq}. {title}）
    sTxtHead = Trim(Request.Form("txthead") & "")
    If Len(sTxtHead) > 200 Then sTxtHead = Left(sTxtHead, 200)
    sTxtItem = Trim(Request.Form("txtitem") & "")
    If Len(sTxtItem) > 120 Then sTxtItem = Left(sTxtItem, 120)
    sRem = Trim(Request.Form("remark") & "")
    ' 列组合：仅接受白名单键，按规范顺序输出
    sColList = ""
    For c = 0 To UBound(colKeyArr)
        If Trim(Request.Form("col_" & colKeyArr(c)) & "") = "1" Then
            If sColList <> "" Then sColList = sColList & ","
            sColList = sColList & colKeyArr(c)
        End If
    Next
    If sColList = "" Then sColList = "seq,colname,title,reporter,duration,source,remark"
    If sSign = "" Then sSign = "制作,审核"
    msg = ""
    If sName = "" Then
        msg = "badname"
    Else
        If sId > 0 Then
            strSql = "UPDATE rundown_tpl SET name='" & RnSqlStr(sName) & "', scope=" & sScope
            strSql = strSql & ", cols='" & RnSqlStr(sColList) & "', headtext='" & RnSqlStr(sHead)
            strSql = strSql & "', signline='" & RnSqlStr(sSign) & "', signstyle=" & sStyle
            strSql = strSql & ", paper=" & sPaper
            strSql = strSql & ", defcol='" & RnSqlStr(sDef) & "'"
            strSql = strSql & ", titleprefix='" & RnSqlStr(sPfx) & "'"
            strSql = strSql & ", headprefix=" & sHp
            strSql = strSql & ", txthead='" & RnSqlStr(sTxtHead) & "'"
            strSql = strSql & ", txtitem='" & RnSqlStr(sTxtItem) & "'"
            strSql = strSql & ", remark='" & RnSqlStr(sRem) & "' WHERE id=" & sId
        Else
            strSql = "INSERT INTO rundown_tpl (name, scope, cols, headtext, signline, signstyle, paper, defcol, titleprefix, headprefix, txthead, txtitem, remark) VALUES ('"
            strSql = strSql & RnSqlStr(sName) & "', " & sScope & ", '" & RnSqlStr(sColList) & "', '"
            strSql = strSql & RnSqlStr(sHead) & "', '" & RnSqlStr(sSign) & "', " & sStyle & ", " & sPaper & ", '"
            strSql = strSql & RnSqlStr(sDef) & "', '" & RnSqlStr(sPfx) & "', " & sHp & ", '" & RnSqlStr(sTxtHead) & "', '" & RnSqlStr(sTxtItem) & "', '" & RnSqlStr(sRem) & "')"
        End If
        RnColRegister sDef
        If RnWrite(strSql) Then
            msg = "saved"
        Else
            msg = "fail"
        End If
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=" & msg
    Response.End
End If

' —— 模板删除（GET 链接）：串联单 tpl_id 保留原值，打印时自动回退 ——
If act = "del" Then
    Dim dTid
    dTid = RnValLng(Request.QueryString("id"))
    If dTid > 0 Then
        RnWrite "DELETE FROM rundown_tpl WHERE id=" & dTid
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=deleted"
    Response.End
End If

' —— 审播单模板保存（POST）/ 删除（GET）——
If act = "fsave" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim fId, fName, fHead, fRows, fRem, fPaper, fPfx, fHp
    fId = RnValLng(Request.Form("fid"))
    fName = Trim(Request.Form("fname") & "")
    fHead = Trim(Request.Form("fhead") & "")
    fRows = Replace(Request.Form("frowdef") & "", vbCrLf, vbLf)
    fRows = Replace(fRows, vbCr, vbLf)
    If Len(fRows) > 4000 Then fRows = Left(fRows, 4000)
    fRem = Trim(Request.Form("frem") & "")
    ' 纸张方向：0 横向（左右两栏）/ 1 纵向（上下两篇），两种皆每页两篇
    fPaper = RnValLng(Request.Form("fpaper"))
    If fPaper <> 1 Then fPaper = 0
    ' 标题前缀令牌（与串联单同款）：{platform} 平台 / {type} 类型标签 / {col} 专栏标签
    fPfx = Trim(Request.Form("ftitleprefix") & "")
    If Len(fPfx) > 60 Then fPfx = Left(fPfx, 60)
    ' 表头 {title} 是否带前缀（0/1）：1=表头也用带前缀标题（原为固定取原稿标题）
    fHp = RnValLng(Request.Form("fheadprefix"))
    If fHp <> 1 Then fHp = 0
    If fHead = "" Then fHead = "审播单"
    msg = ""
    If fName = "" Or Trim(fRows) = "" Then
        msg = "fbad"
    Else
        If fId > 0 Then
            strSql = "UPDATE docform_tpl SET name='" & RnSqlStr(fName) & "', headtext='" & RnSqlStr(fHead)
            strSql = strSql & "', rowdef='" & RnSqlStr(fRows) & "', paper=" & fPaper
            strSql = strSql & ", titleprefix='" & RnSqlStr(fPfx) & "'"
            strSql = strSql & ", headprefix=" & fHp
            strSql = strSql & ", remark='" & RnSqlStr(fRem) & "' WHERE id=" & fId
        Else
            strSql = "INSERT INTO docform_tpl (name, headtext, rowdef, paper, titleprefix, headprefix, remark) VALUES ('"
            strSql = strSql & RnSqlStr(fName) & "', '" & RnSqlStr(fHead) & "', '" & RnSqlStr(fRows)
            strSql = strSql & "', " & fPaper & ", '" & RnSqlStr(fPfx) & "', " & fHp & ", '" & RnSqlStr(fRem) & "')"
        End If
        If RnWrite(strSql) Then
            msg = "saved"
        Else
            msg = "fail"
        End If
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=" & msg
    Response.End
End If
If act = "fdel" Then
    Dim fDId
    fDId = RnValLng(Request.QueryString("id"))
    If fDId > 0 Then
        RnWrite "DELETE FROM docform_tpl WHERE id=" & fDId
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=fdeleted"
    Response.End
End If

' —— 栏目字典管理：新增（POST）/ 删除（GET）——
If act = "coladd" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim cName
    cName = Trim(Request.Form("name") & "")
    If cName <> "" And Len(cName) <= 50 Then
        RnColRegister cName
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=colsaved"
    Response.End
End If
If act = "colDel" Then
    Dim cDId
    cDId = RnValLng(Request.QueryString("id"))
    If cDId > 0 Then
        RnWrite "DELETE FROM rundown_col WHERE id=" & cDId
    End If
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=coldeleted"
    Response.End
End If

' —— XLSX 导出模板上传（multipart POST）：串联单 XLSX 模板导出用 ——
' 落盘 templates/up_tmp → G3ZIP 验证为有效工作簿（必含 xl/workbook.xml）→ 就位 templates/rundown.xlsx
If act = "xlsxup" And UCase(Request.ServerVariables("REQUEST_METHOD") & "") = "POST" Then
    Dim fsoX, upX, savedN, upTmpL, oi1, tmpName, tmpRel, okZip, zX, zl, zi1
    Set fsoX = Server.CreateObject("G3FILES")
    If Not fsoX.Exists("templates/up_tmp") Then fsoX.Mkdir "templates/up_tmp"
    upTmpL = fsoX.List("templates/up_tmp")
    If IsArray(upTmpL) Then
        For oi1 = 0 To UBound(upTmpL)
            fsoX.Delete "templates/up_tmp/" & upTmpL(oi1)
        Next
    End If
    savedN = -1
    Err.Clear
    On Error Resume Next
    Set upX = Server.CreateObject("Persits.Upload")
    If Err.Number = 0 Then
        upX.AllowExtensions "xlsx"
        upX.SetUseAllowedOnly True
        upX.SetMaxSize 8388608
        savedN = upX.Save("templates/up_tmp")
    End If
    If Err.Number <> 0 Then savedN = -1
    On Error GoTo 0
    tmpName = ""
    If savedN = 1 Then
        upTmpL = fsoX.List("templates/up_tmp")
        If IsArray(upTmpL) Then
            If UBound(upTmpL) >= 0 Then tmpName = upTmpL(0) & ""
        End If
    End If
    tmpRel = "templates/up_tmp/" & tmpName
    okZip = False
    If tmpName <> "" Then
        Set zX = Server.CreateObject("G3ZIP")
        If zX.Open(tmpRel) Then
            zl = zX.List()
            For zi1 = 0 To UBound(zl)
                If zl(zi1) = "xl/workbook.xml" Then okZip = True
            Next
            zX.Close
        End If
        Set zX = Nothing
    End If
    If Not okZip Then
        If tmpName <> "" Then fsoX.Delete tmpRel
        RnRelease
        Response.Redirect "rundown_tpl.asp?msg=xlsxup_bad"
        Response.End
    End If
    If fsoX.Exists("templates/rundown.xlsx") Then fsoX.Delete "templates/rundown.xlsx"
    fsoX.Copy tmpRel, "templates/rundown.xlsx"
    fsoX.Delete tmpRel
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=xlsxup_ok"
    Response.End
End If
' —— XLSX 导出模板删除（GET 链接）——
If act = "xlsxdel" Then
    Dim fsoX2
    Set fsoX2 = Server.CreateObject("G3FILES")
    fsoX2.Delete "templates/rundown.xlsx"
    Set fsoX2 = Nothing
    RnRelease
    Response.Redirect "rundown_tpl.asp?msg=xlsxdel"
    Response.End
End If

' —— 模板列表 ——
Dim lIds(), lNames(), lScopes(), lColsL(), lHeads(), lSigns(), lRems(), lStyles(), lPapers(), lDefs(), lPfxs(), lHps(), lTxtHeads(), lTxtItems(), lCnt
lCnt = 0
ReDim lIds(49)
ReDim lNames(49)
ReDim lScopes(49)
ReDim lColsL(49)
ReDim lHeads(49)
ReDim lSigns(49)
ReDim lRems(49)
ReDim lStyles(49)
ReDim lPapers(49)
ReDim lDefs(49)
ReDim lPfxs(49)
ReDim lHps(49)
ReDim lTxtHeads(49)
ReDim lTxtItems(49)
Set rsL = RnQ("SELECT id, name, scope+0 AS scopeNum, cols, headtext, signline, remark, signstyle+0 AS styleNum, paper+0 AS paperNum, defcol, titleprefix, headprefix+0 AS hpNum, txthead, txtitem FROM rundown_tpl ORDER BY id")
Do While Not rsL.EOF
    If lCnt > 49 Then Exit Do
    lIds(lCnt) = CLng(rsL("id") & "")
    lNames(lCnt) = rsL("name") & ""
    lScopes(lCnt) = CLng(rsL("scopeNum") & "")
    lColsL(lCnt) = rsL("cols") & ""
    lHeads(lCnt) = rsL("headtext") & ""
    lSigns(lCnt) = rsL("signline") & ""
    lRems(lCnt) = rsL("remark") & ""
    lStyles(lCnt) = CLng(rsL("styleNum") & "")
    lPapers(lCnt) = CLng(rsL("paperNum") & "")
    lDefs(lCnt) = rsL("defcol") & ""
    lPfxs(lCnt) = rsL("titleprefix") & ""
    lHps(lCnt) = CLng(rsL("hpNum") & "")
    lTxtHeads(lCnt) = rsL("txthead") & ""
    lTxtItems(lCnt) = rsL("txtitem") & ""
    lCnt = lCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' 侧栏高亮标识（admin_menu.asp 用；编辑=资源管理菜单，管理员=管理中心菜单）
Dim adminCur
adminCur = "tpl"

' —— 审播单模板列表 ——
Dim fIds(), fNames(), fHeads(), fRows(), fRems(), fPapers(), fPfxs(), fHps(), fCnt
fCnt = 0
ReDim fIds(49)
ReDim fNames(49)
ReDim fHeads(49)
ReDim fRows(49)
ReDim fRems(49)
ReDim fPapers(49)
ReDim fPfxs(49)
ReDim fHps(49)
Set rsL = RnQ("SELECT id, name, headtext, rowdef, paper+0 AS paperNum, remark, titleprefix, headprefix+0 AS hpNum FROM docform_tpl ORDER BY id")
Do While Not rsL.EOF
    If fCnt > 49 Then Exit Do
    fIds(fCnt) = CLng(rsL("id") & "")
    fNames(fCnt) = rsL("name") & ""
    fHeads(fCnt) = rsL("headtext") & ""
    fRows(fCnt) = rsL("rowdef") & ""
    fRems(fCnt) = rsL("remark") & ""
    fPapers(fCnt) = CLng(rsL("paperNum") & "")
    fPfxs(fCnt) = rsL("titleprefix") & ""
    fHps(fCnt) = CLng(rsL("hpNum") & "")
    fCnt = fCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' —— 栏目字典列表 ——
Dim cIds(), cNames(), cCnt
cCnt = 0
ReDim cIds(99)
ReDim cNames(99)
Set rsL = RnQ("SELECT id, name FROM rundown_col ORDER BY sortno, id LIMIT 100")
Do While Not rsL.EOF
    If cCnt > 99 Then Exit Do
    cIds(cCnt) = CLng(rsL("id") & "")
    cNames(cCnt) = rsL("name") & ""
    cCnt = cCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

' —— XLSX 导出模板就绪状态（打印页「下载 → XLSX 模板」入口依赖此文件）——
Dim fsoX3, xlsxReady, xlsxSize
Set fsoX3 = Server.CreateObject("G3FILES")
xlsxReady = fsoX3.Exists("templates/rundown.xlsx")
xlsxSize = 0
If xlsxReady Then xlsxSize = fsoX3.Size("templates/rundown.xlsx")
Set fsoX3 = Nothing

RnRelease
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "模板与栏目管理" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/rundown.css?v=20261020">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <% ' 标头行置于页级（与全站一致：标题左上角、操作右对齐），侧栏其下 %>
    <div class="page-head">
      <h1 class="title is-4">模板与栏目管理</h1>
      <div class="page-head-actions">
        <a class="button is-light" href="rundown.asp"><span class="icon is-small"><i data-lucide="arrow-left"></i></span><span>返回串联单</span></a>
      </div>
    </div>
    <div class="columns">
      <% ' 资源管理侧栏（编辑：标签管理 + 模板与栏目管理；管理员：管理中心完整菜单） %>
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
<%If msg = "saved" Then%>
    <div class="notification is-success is-light py-2">模板已保存。</div>
<%ElseIf msg = "badname" Then%>
    <div class="notification is-danger is-light py-2">模板名称必填。</div>
<%ElseIf msg = "fail" Then%>
    <div class="notification is-danger is-light py-2">保存失败，请重试。</div>
<%ElseIf msg = "deleted" Then%>
    <div class="notification is-info is-light py-2">模板已删除（使用该模板的串联单打印时将回退到其余模板）。</div>
<%ElseIf msg = "colsaved" Then%>
    <div class="notification is-success is-light py-2">栏目已保存（重名自动合并）。</div>
<%ElseIf msg = "coldeleted" Then%>
    <div class="notification is-info is-light py-2">栏目已删除。</div>
<%ElseIf msg = "fbad" Then%>
    <div class="notification is-danger is-light py-2">审播单模板的名称与行定义均为必填。</div>
<%ElseIf msg = "fdeleted" Then%>
    <div class="notification is-info is-light py-2">审播单模板已删除（生成时将回退到其余模板）。</div>
<%ElseIf msg = "xlsxup_ok" Then%>
    <div class="notification is-success is-light py-2">XLSX 导出模板已更新，打印页「下载 → XLSX 模板」即刻生效。</div>
<%ElseIf msg = "xlsxup_bad" Then%>
    <div class="notification is-danger is-light py-2">上传的文件不是有效的 .xlsx 工作簿，请检查后重试（.xls 请先另存为 .xlsx）。</div>
<%ElseIf msg = "xlsxup_fail" Then%>
    <div class="notification is-danger is-light py-2">上传失败，请重试（仅支持 .xlsx，8MB 以内）。</div>
<%ElseIf msg = "xlsxdel" Then%>
    <div class="notification is-info is-light py-2">XLSX 导出模板已删除，打印页导出方式恢复为仅硬布局。</div>
<%End If%>

    <% ' 模板列表：编辑/新建走弹窗（data-* 预填，js/rundown_tpl.js）。
       ' 各板块纵向全宽排列：外层已有侧栏，内层再并排分栏在任何笔记本宽度
       ' 都会挤压右侧（实测），故不使用嵌套 columns %>

        <div class="box">
          <div class="level mb-2">
            <div class="level-left">
              <div class="level-item"><h2 class="title is-6 mb-0">打印模板（<%=lCnt%>）</h2></div>
            </div>
            <div class="level-right">
              <div class="level-item">
                <button type="button" class="button is-small is-link" id="tplNewBtn">
                  <span class="icon is-small"><i data-lucide="plus"></i></span><span>新建模板</span>
                </button>
              </div>
            </div>
          </div>
<%If lCnt = 0 Then%>
          <p class="has-text-grey is-size-7">还没有模板；系统就绪时会自动播种两套默认模板。</p>
<%Else%>
          <div class="table-container">
          <table class="table is-fullwidth is-striped is-narrow">
          <thead>
          <tr><th>名称</th><th>适用</th><th>默认栏目</th><th>列</th><th>手签行</th><th>签名形态</th><th>纸张</th><th>操作</th></tr>
          </thead>
          <tbody>
<%
Dim li2, colCntShow, styleName, paperName
For li2 = 0 To lCnt - 1
    colCntShow = UBound(Split(lColsL(li2), ",")) + 1
    If lStyles(li2) = 1 Then
        styleName = "表格"
    Else
        styleName = "横线"
    End If
    If lPapers(li2) = 1 Then
        paperName = "A4 纵向"
    Else
        paperName = "A4 横向"
    End If
%>
          <tr>
            <td><%=RnHTM(lNames(li2))%><%If lRems(li2) <> "" Then%><p class="help mb-0"><%=RnHTM(lRems(li2))%></p><%End If%></td>
            <td><span class="tag is-light"><%=RnScopeName(lScopes(li2))%></span></td>
            <td class="is-size-7"><%If lDefs(li2) = "" Then%><span class="has-text-grey">—</span><%Else%><%=RnHTM(lDefs(li2))%><%End If%></td>
            <td class="is-size-7"><%=colCntShow%> 列</td>
            <td class="is-size-7"><%=RnHTM(lSigns(li2))%></td>
            <td><span class="tag is-light"><%=styleName%></span></td>
            <td class="is-size-7"><%=paperName%></td>
            <td class="td-actions">
              <button type="button" class="button is-small is-link is-light tpl-edit-btn"
                data-id="<%=lIds(li2)%>" data-name="<%=RnHTM(lNames(li2))%>" data-scope="<%=lScopes(li2)%>"
                data-cols="<%=RnHTM(lColsL(li2))%>" data-head="<%=RnHTM(lHeads(li2))%>"
                data-sign="<%=RnHTM(lSigns(li2))%>" data-style="<%=lStyles(li2)%>" data-paper="<%=lPapers(li2)%>" data-defcol="<%=RnHTM(lDefs(li2))%>" data-prefix="<%=RnHTM(lPfxs(li2))%>" data-rem="<%=RnHTM(lRems(li2))%>" data-hp="<%=lHps(li2)%>" data-txthead="<%=RnHTM(lTxtHeads(li2))%>" data-txtitem="<%=RnHTM(lTxtItems(li2))%>">
                <span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span>
              </button>
              <a class="button is-small is-danger is-light" href="rundown_tpl.asp?act=del&amp;id=<%=lIds(li2)%>" data-confirm="确定删除该模板吗？" data-danger>删除</a>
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

        <% ' 审播单模板：单篇稿件的审签表单（行定义可调；与稿件库批量「生成审播单」配套） %>
        <div class="box mt-3">
          <div class="level mb-2">
            <div class="level-left">
              <div class="level-item"><h2 class="title is-6 mb-0">审播单模板（<%=fCnt%>）</h2></div>
            </div>
            <div class="level-right">
              <div class="level-item">
                <button type="button" class="button is-small is-link" id="ftplNewBtn">
                  <span class="icon is-small"><i data-lucide="plus"></i></span><span>新建审播单模板</span>
                </button>
              </div>
            </div>
          </div>
          <% ' 语法说明整体收进「新建/编辑」弹窗（那才是编辑行定义的地方），
             ' 列表区只留一行指路，版面保持干净 %>
          <p class="help mt-0 mb-2">行定义语法、取值键速查与排版细则见「新建审播单模板」／「编辑」弹窗。</p>
<%If fCnt = 0 Then%>
          <p class="has-text-grey is-size-7">还没有审播单模板；系统就绪时会自动播种默认模板。</p>
<%Else%>
          <div class="table-container">
          <table class="table is-fullwidth is-striped is-narrow">
          <thead>
          <tr><th>名称</th><th>表头</th><th>行数</th><th>纸张</th><th>备注</th><th>操作</th></tr>
          </thead>
          <tbody>
<%
Dim fi, fRowCnt
For fi = 0 To fCnt - 1
    fRowCnt = UBound(Split(Replace(fRows(fi), vbCr, ""), vbLf)) + 1
%>
          <tr>
            <td><%=RnHTM(fNames(fi))%></td>
            <td class="is-size-7"><%=RnHTM(fHeads(fi))%></td>
            <td class="is-size-7"><%=fRowCnt%> 行</td>
            <td class="is-size-7"><%If fPapers(fi) = 1 Then%>A4 纵向（上下两篇）<%Else%>A4 横向（左右两篇）<%End If%></td>
            <td class="is-size-7"><%=RnHTM(fRems(fi))%></td>
            <td class="td-actions">
              <button type="button" class="button is-small is-link is-light ftpl-edit-btn"
                data-fid="<%=fIds(fi)%>" data-fname="<%=RnHTM(fNames(fi))%>" data-fhead="<%=RnHTM(fHeads(fi))%>"
                data-frows="<%=Replace(RnHTM(fRows(fi)), vbLf, "&#10;")%>" data-fpaper="<%=fPapers(fi)%>" data-fprefix="<%=RnHTM(fPfxs(fi))%>" data-frem="<%=RnHTM(fRems(fi))%>" data-fhp="<%=fHps(fi)%>">
                <span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span>
              </button>
              <a class="button is-small is-danger is-light" href="rundown_tpl.asp?act=fdel&amp;id=<%=fIds(fi)%>" data-confirm="确定删除该审播单模板吗？" data-danger>删除</a>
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
        <% ' 栏目字典：编排页栏目输入建议；保存条目时新栏目自动收录 %>
        <div class="box">
          <h2 class="title is-6 mb-2">栏目字典（<%=cCnt%>）</h2>
          <p class="help mt-0 mb-2">编排页「栏目」输入建议来源；保存条目时输入的新栏目会自动收录。</p>
          <form method="post" action="rundown_tpl.asp?act=coladd" class="field has-addons mb-2">
            <div class="control is-expanded">
              <input class="input is-small" type="text" name="name" maxlength="50" placeholder="栏目名称" required>
            </div>
            <div class="control">
              <button type="submit" class="button is-small is-link"><span class="icon is-small"><i data-lucide="plus"></i></span><span class="is-hidden-mobile">新增</span></button>
            </div>
          </form>
<%If cCnt = 0 Then%>
          <p class="has-text-grey is-size-7 mb-0">暂无栏目。</p>
<%Else%>
          <% ' 标签云布局：横向填充换行，充分利用宽度；删除钮内嵌于标签，天然对齐 %>
          <div class="rd-col-cloud">
            <div class="field is-grouped is-grouped-multiline mb-0">
<%
Dim ci
For ci = 0 To cCnt - 1
%>
              <div class="control">
                <span class="tag is-light is-medium"><%=RnHTM(cNames(ci))%><a class="delete is-small" href="rundown_tpl.asp?act=colDel&amp;id=<%=cIds(ci)%>" data-confirm="确定删除栏目「<%=RnHTM(cNames(ci))%>」吗？" data-danger aria-label="删除栏目 <%=RnHTM(cNames(ci))%>" title="删除"></a></span>
              </div>
<%
Next
%>
            </div>
          </div>
<%End If%>
        </div>
        <% ' XLSX 导出模板（串联单）：用户自排空表 + 令牌 → 原生 xlsx 逐格填充下载 %>
        <div class="box">
          <h2 class="title is-6 mb-2">XLSX 导出模板（串联单）</h2>
          <p class="help mt-0 mb-2">上传自行排版的 .xlsx 空表作为串联单导出模板：打印页「下载」选「XLSX 模板」即按此表逐格填充生成。仅支持 .xlsx（8MB 内），.xls 请先另存为 .xlsx。</p>
<%If xlsxReady Then%>
          <p class="is-size-7 mb-2"><span class="tag is-success is-light mb-0">已就绪</span>　<code>templates/rundown.xlsx</code>（<%=xlsxSize%> 字节）　<a href="templates/rundown.xlsx" title="下载当前模板核对">下载当前模板</a></p>
<%Else%>
          <p class="is-size-7 mb-2"><span class="tag is-light mb-0">未上传</span>　打印页「下载」仅提供硬布局 doc。</p>
<%End If%>
          <p class="is-size-7 mb-1">占位令牌（写在单元格文本里，替换后不留痕）：</p>
          <ul class="is-size-7 ml-4 mt-0 mb-2">
            <li>表头/任意单元格：<code>{sitename}</code> 台名、<code>{date}</code> 播出日期、<code>{title}</code> 单据标题、<code>{col}</code> 整单栏目、<code>{totdur}</code> 总时长</li>
            <li>条目块（含下列令牌的连续行，按条数自动克隆，样式/合并/行高原样保留）：<code>{i_seq}</code> 序号、<code>{i_colname}</code> 栏目、<code>{i_title}</code> 标题、<code>{i_reporter}</code> 记者、<code>{i_duration}</code> 时长、<code>{i_source}</code> 来源、<code>{i_remark}</code> 备注</li>
          </ul>
          <form method="post" action="rundown_tpl.asp?act=xlsxup" enctype="multipart/form-data" class="field has-addons mb-2">
            <div class="control is-expanded">
              <input class="input is-small" type="file" name="tplfile" accept=".xlsx" required>
            </div>
            <div class="control">
              <button type="submit" class="button is-small is-link"><span class="icon is-small"><i data-lucide="upload"></i></span><span class="is-hidden-mobile">上传<%If xlsxReady Then%>替换<%End If%></span></button>
            </div>
          </form>
<%If xlsxReady Then%>
          <a class="button is-small is-danger is-light" href="rundown_tpl.asp?act=xlsxdel" data-confirm="确定删除 XLSX 导出模板吗？删除后打印页仅保留硬布局导出。" data-danger>删除模板</a>
<%End If%>
        </div>
      </div>
    </div>
  </div>
</section>

<% ' 模板编辑弹窗（新建/编辑共用；js/rundown_tpl.js 预填与开关） %>
<div class="modal" id="tplModal">
  <div class="modal-background" data-close-tpl></div>
  <div class="modal-card rd-tpl-modal">
    <header class="modal-card-head">
      <p class="modal-card-title" id="tplModalTitle">编辑模板</p>
      <button type="button" class="delete" aria-label="关闭" data-close-tpl></button>
    </header>
    <form method="post" action="rundown_tpl.asp?act=save">
      <section class="modal-card-body">
        <input type="hidden" name="id" id="tplFId" value="0">
        <div class="field">
          <label class="label is-small mb-0">模板名称</label>
          <div class="control"><input class="input is-small" type="text" name="name" id="tplFName" maxlength="50" required></div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">适用范围</label>
          <div class="control is-flex" style="gap:.4rem 1rem;">
            <label class="radio is-size-7"><input type="radio" name="scope" value="0" id="tplScope0">通用</label>
            <label class="radio is-size-7"><input type="radio" name="scope" value="1" id="tplScope1">标准稿件</label>
            <label class="radio is-size-7"><input type="radio" name="scope" value="2" id="tplScope2">新媒体</label>
          </div>
        </div>
        <% ' 参数分组页签：模板参数随功能增长，按用途分三组降低表单密度 %>
        <div class="tabs is-small mb-0" id="tplTabs">
          <ul>
            <li class="is-active" data-tpane="tpane1"><a>打印表格</a></li>
            <li data-tpane="tpane2"><a>标题前缀</a></li>
            <li data-tpane="tpane3"><a>纯文本导出</a></li>
          </ul>
        </div>
        <div class="tpl-pane" id="tpane1">
        <div class="field">
          <label class="label is-small mb-0">表格列</label>
          <p class="help mt-0 mb-1">至少一列；列序按规范固定。</p>
          <div class="control is-flex is-flex-wrap-wrap" style="gap:.4rem 1rem;">
<%
Dim c3
For c3 = 0 To UBound(colKeyArr)
%>
            <label class="checkbox is-size-7"><input type="checkbox" name="col_<%=colKeyArr(c3)%>" value="1" class="tpl-col-cb" data-key="<%=colKeyArr(c3)%>"><%=RnColLabel(colKeyArr(c3))%></label>
<%
Next
%>
          </div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">表头标题</label>
          <div class="control"><input class="input is-small" type="text" name="headtext" id="tplFHead" maxlength="100" placeholder="{sitename} 播出串联单"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{sitename}</code> 站点名</span>
            <span><code>{date}</code> 播出日期</span>
            <span><code>{title}</code> 单据标题</span>
          </div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">手签行</label>
          <p class="help mt-0 mb-1">逗号分隔，如：<code>制作,审核,值班主编</code>。</p>
          <div class="control"><input class="input is-small" type="text" name="signline" id="tplFSign" maxlength="255"></div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">签名形态</label>
          <div class="control is-flex" style="gap:.4rem 1rem;">
            <label class="radio is-size-7"><input type="radio" name="signstyle" value="0" id="tplStyle0">横线（名称：＿＿＿）</label>
            <label class="radio is-size-7"><input type="radio" name="signstyle" value="1" id="tplStyle1">表格（并入大表，签名人各一行）</label>
          </div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">纸张方向</label>
          <div class="control is-flex" style="gap:.4rem 1rem;">
            <label class="radio is-size-7"><input type="radio" name="paper" value="0" id="tplPaper0">A4 横向</label>
            <label class="radio is-size-7"><input type="radio" name="paper" value="1" id="tplPaper1">A4 纵向</label>
          </div>
        </div>
        </div>
        <div class="tpl-pane is-hidden" id="tpane2">
        <div class="field">
          <label class="label is-small mb-0">默认栏目</label>
          <p class="help mt-0 mb-1">新建串联单时预填；条目留空即继承本栏目。</p>
          <div class="control"><input class="input is-small" type="text" name="defcol" id="tplFDef" list="tplColList" maxlength="50" placeholder="如：新闻／专题，留空则不预填"></div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">标题前缀</label>
          <p class="help mt-0 mb-1">拣稿入单时按令牌合成；留空＝不带前缀。</p>
          <div class="control"><input class="input is-small" type="text" name="titleprefix" id="tplFPfx" maxlength="60" placeholder="{platform}{type}{col}"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{platform}</code> 平台（标准／新媒）</span>
            <span><code>{type}</code> 类型标签（如 时政）</span>
            <span><code>{col}</code> 专栏标签（可多个）</span>
          </div>
          <p class="help mt-1 mb-0">缺项自动略去，例：<code>{type}{col}</code> → 【时政】【中国农民丰收节】稿件标题</p>
        </div>
        <div class="field">
          <label class="checkbox is-size-7"><input type="checkbox" name="headprefix" id="tplFHp" value="1"> 单据表头也带前缀（表头 <code>{title}</code>）</label>
          <p class="help mb-0">勾选后，打印/导出的单据表头 <code>{title}</code> 也显示带前缀标题——串联单是整单、无平台/类型，故只取<strong>【整单栏目】</strong>+本单标题；不勾选则表头只用原单标题（默认）。</p>
        </div>
        </div>
        <div class="tpl-pane is-hidden" id="tpane3">
        <div class="field">
          <label class="label is-small mb-0">纯文本导出·开头行</label>
          <p class="help mt-0 mb-1">打印页「纯文本」按钮的复制／下载内容；整单一行。</p>
          <div class="control"><input class="input is-small" type="text" name="txthead" id="tplFTxtHead" maxlength="200" placeholder="{sitename}{colname}（{date}），时长{duration}，节目单如下。"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{sitename}</code> 站点名</span>
            <span><code>{colname}</code> 整单栏目</span>
            <span><code>{date}</code> 播出日期</span>
            <span><code>{duration}</code> 总时长</span>
            <span><code>{title}</code> 单据标题</span>
          </div>
        </div>
        <div class="field mb-0">
          <label class="label is-small mb-0">纯文本导出·条目行</label>
          <p class="help mt-0 mb-1">每条一行，自动编号。</p>
          <div class="control"><input class="input is-small" type="text" name="txtitem" id="tplFTxtItem" maxlength="120" placeholder="{seq}. {title}"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{seq}</code> 序号</span>
            <span><code>{title}</code> 条目标题（已含拣稿前缀）</span>
            <span><code>{colname}</code> 条目栏目</span>
            <span><code>{dur}</code> 条目时长</span>
            <span><code>{remark}</code> 备注</span>
          </div>
        </div>
        </div>
        <datalist id="tplColList">
<%
Dim c4
For c4 = 0 To cCnt - 1
%>
          <option value="<%=RnHTM(cNames(c4))%>">
<%
Next
%>
        </datalist>
        <div class="field mb-0">
          <label class="label is-small mb-0">备注</label>
          <div class="control"><input class="input is-small" type="text" name="remark" id="tplFRem" maxlength="255"></div>
        </div>
      </section>
      <footer class="modal-card-foot">
        <button type="submit" class="button is-link">保存模板</button>
        <button type="button" class="button" data-close-tpl>取消</button>
      </footer>
    </form>
  </div>
</div>

<% ' 审播单模板弹窗（新建/编辑共用；行定义为多行文本域） %>
<div class="modal" id="ftplModal">
  <div class="modal-background" data-close-ftpl></div>
  <div class="modal-card rd-tpl-modal">
    <header class="modal-card-head">
      <p class="modal-card-title" id="ftplModalTitle">新建审播单模板</p>
      <button type="button" class="delete" aria-label="关闭" data-close-ftpl></button>
    </header>
    <form method="post" action="rundown_tpl.asp?act=fsave">
      <section class="modal-card-body">
        <input type="hidden" name="fid" id="ftplFId" value="0">
        <div class="field">
          <label class="label is-small mb-0">模板名称</label>
          <div class="control"><input class="input is-small" type="text" name="fname" id="ftplFName" maxlength="50" required></div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">表头标题</label>
          <div class="control"><input class="input is-small" type="text" name="fhead" id="ftplFHead" maxlength="100" placeholder="{sitename} 审播单"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{sitename}</code> 站点名</span>
            <span><code>{date}</code> 播出日期</span>
            <span><code>{title}</code> 单据标题</span>
          </div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">纸张方向</label>
          <p class="help mt-0 mb-1">均为每页两篇、A5 对切。</p>
          <div class="control is-flex" style="gap:.4rem 1rem;">
            <label class="radio is-size-7"><input type="radio" name="fpaper" value="0" id="fPaper0">A4 横向（左右两篇，沿中线竖切）</label>
            <label class="radio is-size-7"><input type="radio" name="fpaper" value="1" id="fPaper1">A4 纵向（上下两篇，沿中线横切）</label>
          </div>
        </div>
        <div class="field">
          <label class="label is-small mb-0">标题前缀</label>
          <p class="help mt-0 mb-1">拣稿生成时按令牌合成；留空＝不带前缀。</p>
          <div class="control"><input class="input is-small" type="text" name="ftitleprefix" id="ftplFPfx" maxlength="60" placeholder="{type}{col}"></div>
          <div class="rd-syntax-keys is-size-7 mt-1">
            <span><code>{platform}</code> 平台（标准／新媒）</span>
            <span><code>{type}</code> 类型标签（如 时政）</span>
            <span><code>{col}</code> 专栏标签（可多个）</span>
          </div>
          <p class="help mt-1 mb-0">缺项自动略去，例：<code>{type}{col}</code> → 【时政】【中国农民丰收节】稿件标题</p>
        </div>
        <div class="field">
          <label class="checkbox is-size-7"><input type="checkbox" name="fheadprefix" id="ftplFHp" value="1"> 单据表头也带前缀（表头 <code>{title}</code>）</label>
          <p class="help mb-0">勾选后，审播单表头 <code>{title}</code> 也显示带前缀标题（与「稿件标题」格同串，如【时政】原稿标题）；不勾选则表头只用原稿标题（默认）。</p>
        </div>
        <div class="field">
          <label class="label is-small mb-0">行定义</label>
          <p class="help mt-0 mb-1">每行一个表格行；行内可写多个「标签|取值键」，用 <code>;</code> 分隔。</p>
          <div class="control"><textarea class="textarea is-small" name="frowdef" id="ftplFRows" rows="8" spellcheck="false"></textarea></div>
          <% ' 取值键速查与排版细则：原在列表区上方，现随「行定义」字段归位到这里 %>
          <div class="rd-syntax-keys is-size-7 mt-2">
            <span><code>title</code> 标题</span>
            <span><code>reporter</code> 记者</span>
            <span><code>gjdata</code> 播出时间</span>
            <span><code>doctype</code> 类型</span>
            <span><code>tags</code> 标签</span>
            <span><code>status</code> 审稿状态</span>
            <span><code>docid</code> 记录号</span>
            <span><code>content</code> 正文</span>
            <span><code>blank</code> 空白手签栏</span>
          </div>
          <details class="rd-syntax-more">
            <summary>排版细则与生成方式</summary>
            <p class="help mb-0 mt-1">所有行统一为「说明列｜内容列」网格：列宽与列数由最多键的一行决定，键少的行由末个内容格跨列补齐（列上下严格对齐）；标题行预留约 1/4 张 A5，手签行与正文行各有固定书写高度。生成 <b>xls 单文件</b>：每页两篇（A5 对切）、含页面设置与切割参考线。</p>
          </details>
        </div>
        <div class="field mb-0">
          <label class="label is-small mb-0">备注</label>
          <div class="control"><input class="input is-small" type="text" name="frem" id="ftplFRem" maxlength="255"></div>
        </div>
      </section>
      <footer class="modal-card-foot">
        <button type="submit" class="button is-link">保存模板</button>
        <button type="button" class="button" data-close-ftpl>取消</button>
      </footer>
    </form>
  </div>
</div>

<!--#include file="pagefoot.asp"-->
<script src="js/rundown_tpl.js?v=20261008"></script>
</body>
</html>
