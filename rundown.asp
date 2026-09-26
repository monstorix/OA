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
Dim delId, txW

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
        RnRelease
        Response.Redirect "rundown.asp?msg=badinput"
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
        Response.Redirect "rundown.asp?msg=fail"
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
        Response.Redirect "rundown.asp?msg=fail"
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
    Response.Redirect "rundown.asp?msg=deleted"
    Response.End
End If

' ================= 列表渲染 =================
rdFilter = Trim(Request.QueryString("rd") & "")
If rdFilter <> "" Then
    rdFilter = DateNorm(rdFilter, "date")
End If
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
strSql = strSql & " ORDER BY r.id DESC LIMIT 100"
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
    Set rsL = RnQ("SELECT DATE_FORMAT(CURDATE(), '%Y-%m-%d') AS todayS")
    rdShow = rsL("todayS") & ""
    rsL.Close
    Set rsL = Nothing
End If

RnRelease
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "播出串联单" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/rundown.css?v=20261005">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">播出串联单</h1>
      <div class="page-head-actions">
          <form method="get" action="rundown.asp" class="field has-addons mb-0">
            <div class="control">
              <input class="input" type="date" name="rd" value="<%=RnHTM(rdShow)%>" aria-label="播出日期">
            </div>
            <div class="control">
              <button type="submit" class="button is-link"><span class="icon is-small"><i data-lucide="calendar-search"></i></span><span>查看当日</span></button>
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
    <div class="buttons mb-3">
      <button type="button" class="button is-link" id="rdCreateBtn">
        <span class="icon is-small"><i data-lucide="plus"></i></span><span>新建串联单</span>
      </button>
      <button type="button" class="button is-light" id="rdRangeBtn">
        <span class="icon is-small"><i data-lucide="calendar-range"></i></span><span>按日期段批量导出</span>
      </button>
      <a class="button is-light" href="rundown_tpl.asp">
        <span class="icon is-small"><i data-lucide="table-properties"></i></span><span>模板与栏目管理</span>
      </a>
    </div>

<%If listCnt = 0 Then%>
    <div class="box has-text-centered py-5 mt-5">
      <span class="icon is-large has-text-warning"><i data-lucide="clapperboard"></i></span>
      <h2 class="title is-5 mt-3 mb-1">该日期还没有串联单</h2>
      <p class="help mb-0">点上方「新建串联单」创建当日编排。</p>
    </div>
<%Else%>
    <% ' 批量导出工具条：模板选择 + 下载所选（js/rundown.js 打包 zip） %>
    <div class="level mb-1">
      <div class="level-left">
        <div class="level-item">
          <span class="tag is-info is-light" id="rdCount">已选 0 份</span>
          <span class="select is-small ml-2">
            <select id="rdTplSel" aria-label="导出模板">
<%If tplCnt = 0 Then%>
              <option value="0">（暂无模板）</option>
<%Else
    For ti = 0 To tplCnt - 1
%>
              <option value="<%=tplIds(ti)%>"><%=RnHTM(tplNames(ti))%>（<%=RnScopeName(tplScopes(ti))%>）</option>
<%
    Next
End If%>
            </select>
          </span>
          <button type="button" class="button is-small is-link ml-2" id="rdExport">
            <span class="icon is-small"><i data-lucide="download"></i></span><span>打包下载所选</span>
          </button>
        </div>
      </div>
    </div>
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
        <a class="button is-small is-danger is-light" href="rundown.asp?act=del&amp;id=<%=listIds(li)%>" data-confirm="确定删除该串联单及其全部条目吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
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
              <div class="control"><input class="input" type="date" name="rdate" value="<%=RnHTM(rdShow)%>" required></div>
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

    <% ' 日期段批量导出浮层（按钮 #rdRangeBtn 唤起；js/rundown.js 接线） %>
    <div class="modal" id="rangeModal">
      <div class="modal-background" data-close-range></div>
      <div class="modal-card ui-modal-sm">
        <header class="modal-card-head">
          <p class="modal-card-title">按日期段批量导出 / 打印</p>
          <button type="button" class="delete" aria-label="关闭" data-close-range></button>
        </header>
        <section class="modal-card-body">
          <div class="field is-grouped is-grouped-multiline">
            <div class="control">
              <label class="label is-small mb-0">开始日期</label>
              <input class="input" type="date" id="rxFrom" value="<%=RnHTM(rdShow)%>" aria-label="开始日期">
            </div>
            <div class="control">
              <label class="label is-small mb-0">结束日期</label>
              <input class="input" type="date" id="rxTo" value="<%=RnHTM(rdShow)%>" aria-label="结束日期">
            </div>
          </div>
          <div class="field">
            <label class="label is-small mb-0">栏目（可选）</label>
            <div class="control">
              <span class="select is-fullwidth">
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
            </div>
          </div>
          <div class="field">
            <label class="label is-small mb-0">导出模板</label>
            <div class="control">
              <span class="select is-fullwidth">
                <select id="rxTpl" aria-label="导出模板">
                  <option value="0">按各单自身模板</option>
<%
If tplCnt > 0 Then
    For ti = 0 To tplCnt - 1
%>
                  <option value="<%=tplIds(ti)%>"><%=RnHTM(tplNames(ti))%></option>
<%
    Next
End If
%>
                </select>
              </span>
            </div>
          </div>
          <div class="field mb-0">
            <label class="label is-small mb-0">空白补记行（0–20）</label>
            <div class="control">
              <input class="input rx-blank" type="number" id="rxBlank" min="0" max="20" value="8" aria-label="空白补记行数" title="空白补记行数（0–20）">
            </div>
          </div>
          <p class="help mt-2 mb-0">按播出日期段筛选（可限定栏目），一次最多 50 份；合并文件按第一份的纸张方向排版，各单之间自动分页。</p>
        </section>
        <footer class="modal-card-foot">
          <button type="button" class="button is-link" id="rxZip">
            <span class="icon is-small"><i data-lucide="download"></i></span><span>打包下载（每单一文件）</span>
          </button>
          <button type="button" class="button is-light" id="rxMerge">
            <span class="icon is-small"><i data-lucide="files"></i></span><span>合并为单文件</span>
          </button>
        </footer>
      </div>
    </div>

<!--#include file="pagefoot.asp"-->
<script src="js/ziputil.js?v=20260926"></script>
<script src="js/rundown.js?v=20261004"></script>
</body>
</html>
