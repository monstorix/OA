<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' 稿件编辑页
' 编辑器：WangEditor-Next（标准 JS 版本），正文以 HTML 形式存入 doc.DocContent。
' 旧版 WebOffice ActiveX 控件已彻底移除。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim id, docTitle, docReporter, docReporterName, docGjdata, docContent
Dim docType, docSubmit
Dim docStatus, docStatusText, docModder, docModderName, docModtime
Dim docTagMap, rsAllTags, hasTags, tagJs, tagSelJs
Dim strSql, rs, rs1
Dim ownUid, ownOk
Dim repList, rsScore, repJs, initJs, scoreJs, uidTmp, isEditorUi
Dim rsRepAll, mainUid

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
' （color 进 style 属性，必须杜绝引号/特殊字符破坏 HTML）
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

' JS 字符串字面量转义（\ 与 " 加倍、换行转 \r\n 保留语义、< 转义防闭合脚本块），用于向内联脚本输出数据
Function JsStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, """", "\""")
    t = Replace(t, "<", "\u003C")   ' 防 </script> 提前闭合脚本块（输出至内联 JS 时）
    t = Replace(t, Chr(13), "\r")
    t = Replace(t, Chr(10), "\n")
    JsStr = """" & t & """"
End Function

id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

' 归属校验（读端）移至绑定数据加载之后统一判定：
' 记者（jz）可编辑「绑定表中有记录」或「主记者=本人」的稿件（见下方 ownOk 判定），
' 越权访问他人稿件直接回稿件库（bj/admin 不限）

' 新建时的默认值
docTitle = ""
' 稿件类型：type 0=全平台（电视） 1=新媒，默认电视
docType = 0
' doc.Reporter 为 Int，登记记者的用户ID（关联 oauser.id）
docReporter = Session("user_id") & ""
If Not IsNumeric(docReporter) Then docReporter = "0"
docReporterName = Session("user") & ""
docGjdata = Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)
docContent = ""
' 审稿状态：status 0=未审 1=通过 2=不通过；modder 为审稿人用户ID；modtime 为审稿日期
docStatus = 0
docStatusText = "未审"
docModder = ""
docModderName = ""
docModtime = ""
' 标签：docTagMap 记录当前稿件已挂标签ID；hasTags 标记全站是否有可选标签
Set docTagMap = Server.CreateObject("Scripting.Dictionary")
hasTags = False

If id <> 0 Then
    ' 仅查询元数据列，正文（DocContent）单独查询（见下）
    ' status+0 / type+0 显式转整数返回，规避驱动对原始列的布尔/位类型映射
    strSql = "SELECT DocTitle, Reporter, gjdata, Docdata, type+0 AS typeNum, status+0 AS statusNum, modder, modtime FROM doc WHERE id=" & id
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
    If rs.EOF Then
        ' 记录不存在：统一跳转提示页（不再裸文本输出到空白页）
        rs.Close
        Set rs = Nothing
        conn.Close
        Set conn = Nothing
        Response.Redirect "notfound.asp?t=doc"
        Response.End
    End If
    docTitle    = rs("DocTitle") & ""
    docReporter = rs("Reporter") & ""
    If Not IsNumeric(docReporter) Then docReporter = "0"
    docGjdata   = rs("gjdata") & ""
    docSubmit   = rs("Docdata") & ""
    docType     = rs("typeNum") & ""
    If docType = "" Then
        docType = 0
    Else
        docType = CLng(docType)
    End If
    If docType <> 0 And docType <> 1 Then docType = 0
    docStatus   = rs("statusNum") & ""
    If docStatus = "" Then docStatus = 0 Else docStatus = CLng(docStatus)
    docModder   = rs("modder") & ""
    docModtime  = rs("modtime") & ""
    rs.Close
    Set rs = Nothing

    ' 单独按列名读取既有正文（DocContent 为 LONGTEXT，存 HTML），
    ' 与元数据分次查询，避免长字段与短列混查时的游标问题。
    ' 取值采用与上面元数据一致的 rs("col") & "" 直接赋值方式（值上下文，
    ' 默认属性解引用返回字段值，ADO 对 LONGTEXT 会整体返回内容）。
    ' 切勿用 Set x = rs("col") 或把 rs("col") 作为过程实参——那会触发
    ' VBScript "Object required" 求值陷阱（与 BinaryWrite rs("col").Value 同源）。
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open "SELECT DocContent FROM doc WHERE id=" & id, conn, 1, 1
    If Not rs.EOF Then docContent = rs("DocContent") & ""
    rs.Close
    Set rs = Nothing

    ' 读取当前稿件已挂标签ID集合（doc_tags 关联表）
    Set rs = conn.Execute("SELECT tags_id FROM doc_tags WHERE doc_id=" & id)
    Do While Not rs.EOF
        docTagMap(CLng(rs("tags_id"))) = True
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
End If

' 记者显示名解析：doc.Reporter 存用户ID，按 id 反查 oauser 用户名用于展示
' （嵌套守卫：VBScript 的 And 不短路，禁止 "IsNumeric(x) And CLng(x)" 写法）
If IsNumeric(docReporter) Then
    If CLng(docReporter) > 0 Then
        Set rs1 = conn.Execute("SELECT 用户名 FROM oauser WHERE id=" & docReporter)
        If Not rs1.EOF Then docReporterName = rs1("用户名") & ""
        rs1.Close
        Set rs1 = Nothing
    End If
End If
If docReporterName = "" Then docReporterName = "未知记者"

' 主记者（上稿记者）uid：doc.Reporter 数值化；0 表示缺失/悬空（UI 不渲染主记行）
mainUid = 0
If IsNumeric(docReporter) Then
    If CLng(docReporter) > 0 Then mainUid = CLng(docReporter)
End If

' 提交时间规范化为 yyyy-mm-dd（格式同播出时间），空值保持为空
If IsDate(docSubmit) Then
    docSubmit = Left(docSubmit, 10)
Else
    docSubmit = ""
End If

' 播出时间规范化为 yyyy-mm-dd：该列统一为 datetime 存储（历史行时间部分恒为
' 0 点），date 输入框不接受含时间的值，须剥离时间部分后再回填
If IsDate(docGjdata) Then
    docGjdata = Left(docGjdata, 10)
Else
    docGjdata = ""
End If

' 审稿人显示名解析：doc.modder 存审稿人用户ID（关联 oauser.id）。
' 注意：VBScript 的 And 不做短路求值，两侧都会执行——若写成
' "IsNumeric(x) And CLng(x) > 0"，x 为空串时 CLng("") 即抛 Type Mismatch，
' 故必须用嵌套 If 分层守卫（docModder 新建时为空串）
If IsNumeric(docModder) Then
    If CLng(docModder) > 0 Then
        Set rs1 = conn.Execute("SELECT 用户名 FROM oauser WHERE id=" & docModder)
        If Not rs1.EOF Then docModderName = rs1("用户名") & ""
        rs1.Close
        Set rs1 = Nothing
    End If
End If

' 审稿日期规范化为 yyyy-mm-dd（格式同播出时间），空值保持为空
If IsDate(docModtime) Then
    docModtime = Left(docModtime, 10)
Else
    docModtime = ""
End If

' 状态文本
If docStatus = 1 Then
    docStatusText = "已通过"
ElseIf docStatus = 2 Then
    docStatusText = "未通过"
Else
    docStatusText = "未审"
    docStatus = 0
End If

' 播出时间规范化为 yyyy-mm-dd（<input type="date"> 的合法取值格式）：
' 数据库返回 DATETIME（含时间部分）时截取日期段；为空/非法时回退为当天。
' 否则提交空串或带时间的值会触发 MySQL "Incorrect date value"
If IsDate(docGjdata) Then
    docGjdata = Left(docGjdata, 10)
Else
    docGjdata = Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)
End If

' 绑定记者与各自得分（doc_reporters，一稿可多记，分别打分；score 十分制 0~10 可一位小数）
Set repList = Server.CreateObject("Scripting.Dictionary")   ' user_id -> Array(用户名, 得分文本)
If ScoreReady() Then
    If id <> 0 Then
        Set rsScore = conn.Execute("SELECT dr.user_id, u.用户名 AS rname, dr.score" & _
                                   " FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id" & _
                                   " WHERE dr.doc_id = " & id & " ORDER BY dr.user_id")
        Do While Not rsScore.EOF
            repList(CLng(rsScore("user_id"))) = Array(rsScore("rname") & "", rsScore("score") & "")
            rsScore.MoveNext
        Loop
        rsScore.Close
        Set rsScore = Nothing
    End If
End If

' 归属校验（读端）：记者（jz）可编辑「绑定表任一记录」或「主记者=本人」的稿件。
' 置于 ScoreReady 门外：计分表缺失导致绑定为空时仍按主记者放行，绝不越权放行
If id <> 0 And Session("jb") <> "bj" And Session("jb") <> "admin" Then
    ownUid = Session("user_id") & ""
    If Not IsNumeric(ownUid) Then ownUid = "0"
    ownOk = False
    If CLng(ownUid) > 0 Then
        ownOk = repList.Exists(CLng(ownUid))
        If Not ownOk Then
            If mainUid = CLng(ownUid) Then ownOk = True
        End If
    End If
    If Not ownOk Then
        conn.Close
        Set conn = Nothing
        ' 越权读稿：回稿件库并经 denied 标记触发自动消隐弹框提示（gjgl.asp）
        Response.Redirect "gjgl.asp?denied=edit"
        Response.End
    End If
End If
isEditorUi = (Session("jb") = "bj" Or Session("jb") = "admin")
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "编辑稿件" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.4.1/dist/css/style.css" onerror="this.onerror=null;this.href='vendor/wangeditor/style.css';">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">编辑稿件</h1>
    <form name="myform" action="savedoc.asp?id=<%=id%>" method="post" onsubmit="doSubmit(event);">
      <div class="box">
        <div class="field mb-2">
          <label class="label is-small mb-1" for="DocTitle">标题</label>
          <div class="control">
            <input class="input" type="text" id="DocTitle" name="DocTitle" maxlength="100" value="<%=Server.HTMLEncode(docTitle)%>">
          </div>
        </div>

        <div class="columns is-multiline is-variable is-3 mt-0">
          <div class="column is-one-third-desktop is-half-mobile">
            <div class="field">
              <label class="label is-small mb-1">稿件类型</label>
              <div class="control">
                <label class="radio"><input type="radio" name="doctype" value="0"<%If docType = 0 Then%> checked<%End If%>>全平台（电视）</label>
                <label class="radio"><input type="radio" name="doctype" value="1"<%If docType = 1 Then%> checked<%End If%>>新媒</label>
              </div>
            </div>
          </div>
          <div class="column is-one-quarter-desktop is-half-mobile">
            <div class="field">
              <label class="label is-small mb-1" for="gjdata">播出时间</label>
              <div class="control">
                <input class="input is-small" type="date" id="gjdata" name="gjdata" value="<%=Server.HTMLEncode(docGjdata)%>" style="max-width:11em;">
              </div>
            </div>
          </div>
          <div class="column is-half-mobile">
            <div class="field">
              <label class="label is-small mb-1" for="status">审稿状态</label>
              <div class="control is-flex is-align-items-center">
<%If isEditorUi Then%>
                <div class="select is-small"><select id="status" name="status">
                  <option value="0"<%If docStatus = 0 Then%> selected<%End If%>>未审</option>
                  <option value="1"<%If docStatus = 1 Then%> selected<%End If%>>通过</option>
                  <option value="2"<%If docStatus = 2 Then%> selected<%End If%>>不通过</option>
                </select></div>
                <span class="ml-3">当前：<span class="tag <%If docStatus = 1 Then%>is-success<%ElseIf docStatus = 2 Then%>is-danger<%Else%>is-warning is-light<%End If%>"><%=docStatusText%></span></span>
<%Else%>
                <span>当前：<span class="tag <%If docStatus = 1 Then%>is-success<%ElseIf docStatus = 2 Then%>is-danger<%Else%>is-warning is-light<%End If%>"><%=docStatusText%></span></span>
<%End If%>
              </div>
<%If docModderName <> "" Then%>
              <p class="help mb-0">审稿人：<%=Server.HTMLEncode(docModderName)%><%If docModtime <> "" Then%>（<%=Server.HTMLEncode(docModtime)%>）<%End If%></p>
<%End If%>
            </div>
          </div>
        </div>

        <div class="field is-horizontal pt-3" style="border-top:1px solid hsl(0,0%,93%);">
          <div class="field-label is-normal"><label class="label is-small">记者与<br>得分</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <div style="position:relative;">
              <div id="repRows" class="mb-1"></div>
<%If isEditorUi Then%>
              <div id="mainPick" style="display:none;position:absolute;top:0;left:0;z-index:60;background:#fff;border:1px solid hsl(0,0%,86%);border-radius:4px;box-shadow:0 2px 8px rgba(0,0,0,.12);padding:.5rem;width:240px;">
                <input class="input is-small" type="text" id="mainPickSearch" placeholder="输入姓名筛选记者" autocomplete="off">
                <div id="mainPickList" style="max-height:220px;overflow:auto;margin-top:.35rem;"></div>
              </div>
<%End If%>
            </div>
            <details class="mt-1">
              <summary class="is-size-7 has-text-link" style="cursor:pointer;">添加 / 调整合作记者（可多选）</summary>
              <input class="input is-small mt-1" type="text" id="repSearch" placeholder="输入用户名过滤" autocomplete="off" style="max-width:220px;">
              <div id="repListBox" class="mt-1" style="max-height:200px;overflow:auto;border:1px solid hsl(0,0%,90%);border-radius:4px;padding:.25rem .5rem;">
<%
' 全量用户循环：输出合作记者复选框（排除主记者——上稿记者固定绑定、不可解绑）；
' 同时输出 JS 数据（repUsers 全量名单 / repInit 绑定 / repScores 得分）供行渲染
repJs = ""
initJs = ""
scoreJs = ""
Set rsRepAll = conn.Execute("SELECT id, 用户名, 用户类别 FROM oauser ORDER BY id ASC")
Do While Not rsRepAll.EOF
    uidTmp = CLng(rsRepAll("id"))
    If repJs <> "" Then repJs = repJs & ","
    repJs = repJs & uidTmp & ":" & JsStr(rsRepAll("用户名") & "")
    If repList.Exists(uidTmp) Then
        If initJs <> "" Then initJs = initJs & ","
        initJs = initJs & uidTmp
        If scoreJs <> "" Then scoreJs = scoreJs & ","
        scoreJs = scoreJs & uidTmp & ":" & JsStr(repList(uidTmp)(1))
    End If
    If uidTmp <> mainUid Then
%>
                <label class="rep-row" data-name="<%=Server.HTMLEncode(rsRepAll("用户名") & "")%>" style="display:flex;align-items:center;padding:2px 0;">
                  <input type="checkbox" class="rep-cb mr-1" name="rep_<%=uidTmp%>" value="1"<%If repList.Exists(uidTmp) Then%> checked<%End If%>>
                  <span><%=Server.HTMLEncode(rsRepAll("用户名") & "")%><span class="has-text-grey is-size-7">（<%=Server.HTMLEncode(rsRepAll("用户类别") & "")%>）</span></span>
                </label>
<%
    End If
    rsRepAll.MoveNext
Loop
rsRepAll.Close
Set rsRepAll = Nothing
%>
              </div>
            </details>
          </div></div></div>
        </div>
<%If repJs <> "" Then%>
<script>
/* 记者绑定联动：勾选驱动「记者与得分」行渲染（主记者恒居首行）。
   评分只读展示——打分统一在稿件计分页进行，本页不提供分值输入；
   repListCur 随勾选同步提交（保存端按其同步绑定，规避 Form.Key 枚举） */
var repUsers = {<%=repJs%>};
var repInit = [<%=initJs%>];
var repScores = {<%=scoreJs%>};
var mainUid = <%=mainUid%>;
var mainName = <%=JsStr(docReporterName)%>;
var isEditorUiJs = <%=LCase(CStr(isEditorUi))%>;

function escHtmlS(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function repNameOf(uid) {
  // 名单以 repUsers（全量用户）为准：主记者改派后原 mainName 常量已不代表
  // 现主记者，按 uid 查名单才与改派状态一致；名单缺失时回退 mainName
  return repUsers[uid] || mainName;
}
// 勾选保障：改派涉及的原/新主记者在勾选列表中可能没有对应行，补隐藏勾选
var ensureRepCb = function (uid) {
  var cb = document.querySelector('#repListBox .rep-cb[name="rep_' + uid + '"]');
  if (!cb) {
    cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'rep-cb mr-1';
    cb.name = 'rep_' + uid;
    cb.value = '1';
    cb.checked = true;
    cb.style.display = 'none';
    document.getElementById('repListBox').appendChild(cb);
  } else if (!cb.checked) {
    cb.checked = true;
  }
};
function renderReps() {
  var box = document.getElementById('repListBox');
  var checked = [];
  if (box) {
    box.querySelectorAll('.rep-cb').forEach(function (cb) {
      // name 形如 rep_665：剥去 rep_ 前缀取 uid
      if (cb.checked) checked.push(cb.name.replace(/^rep_/, ''));
    });
  } else {
    checked = repInit.slice();
  }
  // 渲染顺序：主记者恒居首行，其后为勾选的合作记者
  var list = [];
  if (mainUid > 0) list.push(mainUid);
  checked.forEach(function (uid) {
    if (String(uid) !== String(mainUid) && list.indexOf(uid) < 0) list.push(uid);
  });
  var rows = '';
  list.forEach(function (uid) {
    var isMain = (String(uid) === String(mainUid));
    var cur = (repScores[uid] !== undefined) ? repScores[uid] : '';
    var mainHtml = isMain ? '<span class="is-size-7 has-text-grey" style="flex:none;">主记</span>' : '';
    var scoreHtml = (cur !== '') ? '<strong>' + escHtmlS(cur) + ' 分</strong>' : '<span class="has-text-grey">尚未评分</span>';
    var delHtml = isMain ? '' : '<button type="button" class="button is-small is-light rep-del" data-uid="' + escHtmlS(uid) + '" title="移除该合作记者">×</button>';
    var badge;
    if (isMain && isEditorUiJs) {
      // 编辑端：主记者徽章即改派入口（▾ 指示可点击，弹出姓名搜索点选浮层）
      badge = '<button type="button" class="tag is-primary main-pick-btn" title="点击改派主记者" style="min-width:6em;justify-content:center;">' + escHtmlS(repNameOf(uid)) + '<span style="font-size:.75em;margin-left:.3em;">▾</span></button>';
    } else {
      badge = '<span class="tag ' + (isMain ? 'is-primary' : 'is-link is-light') + '" style="min-width:6em;justify-content:center;">' + escHtmlS(repNameOf(uid)) + '</span>';
    }
    rows += '<div class="is-flex is-align-items-center mb-1" style="gap:.4rem;">' + badge + mainHtml +
      '<span>' + scoreHtml + '</span>' + delHtml + '</div>';
  });
  document.getElementById('repRows').innerHTML = rows || '<span class="has-text-grey is-size-7">未绑定记者</span>';
  // 隐藏清单：主记者 + 合作记者（保存端按其同步绑定）；主记者改派值同步提交
  var hid = document.getElementsByName('repListCur')[0];
  if (hid) hid.value = list.join(',');
  var mh = document.getElementById('mainReporterHid');
  if (mh) mh.value = mainUid;
  hideMainPick();
}
// 合作记者行内「×」移除：等价于在下拉列表中取消勾选
document.addEventListener('click', function (e) {
  var btn = e.target.closest ? e.target.closest('.rep-del') : null;
  if (!btn) return;
  var uid = btn.getAttribute('data-uid');
  var cb = document.querySelector('#repListBox .rep-cb[name="rep_' + uid + '"]');
  if (cb) cb.checked = false;
  renderReps();
});
// 主记者改派浮层（仅编辑端）：点击首行徽章弹出，姓名搜索 + 点选改派——
// 用户量大时以搜索定位，替代难以翻找的原生下拉
var mainPick = document.getElementById('mainPick');
function hideMainPick() {
  if (mainPick) mainPick.style.display = 'none';
}
function renderMainPick(kw) {
  if (!mainPick) return;
  var k = (kw || '').toLowerCase();
  var html = '';
  for (var uk in repUsers) {
    var nm = repUsers[uk];
    if (k !== '' && nm.toLowerCase().indexOf(k) < 0) continue;
    html += '<div class="mp-item" data-uid="' + escHtmlS(uk) + '">' + escHtmlS(nm) +
      (String(uk) === String(mainUid) ? ' <span class="has-text-grey is-size-7">当前</span>' : '') + '</div>';
  }
  document.getElementById('mainPickList').innerHTML = html || '<div class="has-text-grey is-size-7" style="padding:2px 6px;">无匹配用户</div>';
}
if (mainPick) {
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('.main-pick-btn') : null;
    if (btn) {
      if (mainPick.style.display === 'none') {
        renderMainPick('');
        document.getElementById('mainPickSearch').value = '';
        mainPick.style.display = 'block';
        document.getElementById('mainPickSearch').focus();
      } else {
        hideMainPick();
      }
      return;
    }
    var item = e.target.closest ? e.target.closest('.mp-item') : null;
    if (item) {
      var v = parseInt(item.getAttribute('data-uid'), 10);
      if (!isNaN(v) && v > 0 && String(v) !== String(mainUid)) {
        ensureRepCb(mainUid);   // 原主记者默认保留为合作记者
        mainUid = v;
        ensureRepCb(mainUid);   // 新主记者必须绑定
        renderReps();
      }
      hideMainPick();
      return;
    }
    if (!e.target.closest('#mainPick')) hideMainPick();
  });
  document.addEventListener('input', function (e) {
    if (e.target.id === 'mainPickSearch') renderMainPick(e.target.value.trim());
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') hideMainPick();
  });
}
document.addEventListener('change', function (e) {
  if (e.target.classList && e.target.classList.contains('rep-cb')) renderReps();
});
document.addEventListener('input', function (e) {
  if (e.target.id === 'repSearch') {
    var kw = e.target.value.trim();
    document.querySelectorAll('#repListBox .rep-row').forEach(function (row) {
      row.style.display = (kw === '' || row.getAttribute('data-name').indexOf(kw) >= 0) ? '' : 'none';
    });
  }
});
document.addEventListener('DOMContentLoaded', renderReps);
</script>
<input type="hidden" name="repListCur" value="<%=initJs%>">
<input type="hidden" name="mainReporter" id="mainReporterHid" value="<%=mainUid%>">
<%End If%>
        <div class="field is-horizontal pt-3" style="border-top:1px solid hsl(0,0%,93%);">
          <div class="field-label is-normal"><label class="label is-small">标签</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <span id="tagSelBox" class="tag-sel"></span>
            <input type="text" id="tagSearch" class="input is-small" style="width:220px;display:inline-block;" placeholder="输入关键字筛选标签，点选加入" autocomplete="off">
            <input type="button" id="tagToggle" class="button is-small" value="展开全部" style="display:none;" onclick="toggleTagList();">
            <span id="tagList"></span>
<%
' 全站标签数据与当前稿件已选标签输出为 JS 数组，由前端渲染搜索+点选控件
' （隐藏域 tagid 由脚本维护，保存时随表单提交，后端同步逻辑不变）
tagJs = ""
tagSelJs = ""
Set rsAllTags = conn.Execute("SELECT id, name, color FROM tags ORDER BY id ASC")
Do While Not rsAllTags.EOF
    hasTags = True
    If tagJs <> "" Then tagJs = tagJs & ","
    ' 严格 JSON 格式（键带引号），供前端 JSON.parse 解析
    tagJs = tagJs & "{""id"":" & CLng(rsAllTags("id")) & ",""name"":" & JsStr(rsAllTags("name") & "") & ",""color"":" & JsStr(TagColor(rsAllTags("color"))) & "}"
    If docTagMap.Exists(CLng(rsAllTags("id"))) Then
        If tagSelJs <> "" Then tagSelJs = tagSelJs & ","
        tagSelJs = tagSelJs & CStr(CLng(rsAllTags("id")))
    End If
    rsAllTags.MoveNext
Loop
rsAllTags.Close
Set rsAllTags = Nothing
' 标签数据输出完毕，此后仅渲染静态表单：释放连接
conn.Close
Set conn = Nothing
%>
            <input type="hidden" id="tagData" value="<%=Server.HTMLEncode(tagJs)%>">
            <input type="hidden" id="tagSelData" value="<%=tagSelJs%>">
<%If Not hasTags Then%>
            <span class="has-text-grey is-size-7">暂无可选标签，可由编辑在「标签管理」中创建</span>
<%End If%>
          </div></div></div>
        </div>
        <input type="hidden" id="docTypeVal" value="<%=docType%>">
        <input type="hidden" id="ReporterName" value="<%=Server.HTMLEncode(docReporterName)%>">
        <input type="hidden" id="docSubmitTime" value="<%=Server.HTMLEncode(docSubmit)%>">
        <input type="hidden" id="modderNameVal" value="<%=Server.HTMLEncode(docModderName)%>">
        <input type="hidden" id="modTimeVal" value="<%=Server.HTMLEncode(docModtime)%>">
      </div>

      <div class="field is-grouped">
        <div class="control"><button class="button is-primary is-link" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存到服务器</span></button></div>
        <div class="control"><button class="button" type="button" onclick="printDoc();">打印</button></div>
        <div class="control"><button class="button is-light" type="button" onclick="returnToList();">返回</button></div>
      </div>

      <div class="editor-area mb-4">
        <div id="toolbar-container"></div>
        <div id="editor-container"></div>
        <!-- 编辑前的既有正文（经 HTMLEncode 安全嵌入），供编辑器初始化 -->
        <textarea id="InitialContent" style="display:none;"><%=Server.HTMLEncode(docContent)%></textarea>
        <!-- 编辑器 HTML 正文，提交前由编辑器同步至此隐藏域 -->
        <textarea name="EditorContent" id="EditorContent" style="display:none;"></textarea>
      </div>
    </form>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
<script src="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.4.1/dist/index.js"></script>
<script>
// CDN 不可用（离线/被墙）时回退到本地副本；initEditor 的重试机制会等 wangEditor 就绪
window.wangEditor || document.write('<script src="vendor/wangeditor/index.js"><\/script>');
</script>
<script>
let editor = null;

// —— 旧稿遗留样式适配 ——
// 旧版正文样式存于 <style> 块与 class，WangEditor 解析时会丢弃 <style> 块和
// class 属性。此处：①净化 CSS（防 XSS）②把可判定规则按优先级内联到元素
// style（编辑器模型仅保留内联样式，可随编辑往返）③余下规则以 #editor-container
// 作用域注入编辑区显示；保存/打印时净化后的 CSS 以 <style data-legacy="1">
// 随正文写回，下次打开幂等重处理，保证迁移旧稿样式不丢失。
let legacyCss = '';
const FONT_PROPS = ['color', 'font-family', 'font-size', 'background-color'];

const sanitizeLegacyCss = (css) => {
  if (typeof css !== 'string') return '';
  let s = css.slice(0, 65536)
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/<[^>]*>?/g, '')
    .replace(/`/g, "'")
    .replace(/@(import|charset)[^;{}]*;?/gi, '')
    .replace(/(expression\s*\(|javascript\s*:|vbscript\s*:|-moz-binding|behavior\s*:)/gi, '')
    .replace(/url\(\s*(['"]?)\s*data:(?!image\/)/gi, 'url($1x:')
    .replace(/position\s*:\s*fixed/gi, 'position:static');
  return s.trim();
};

const collectLegacyRules = (css) => {
  const rules = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(css)) !== null) {
    const prelude = m[1].trim();
    if (!prelude || prelude.charAt(0) === '@') continue;
    const decls = {};
    m[2].split(';').forEach((d) => {
      const i = d.indexOf(':');
      if (i > 0) {
        const k = d.slice(0, i).trim().toLowerCase();
        const v = d.slice(i + 1).replace(/!important/gi, '').trim();
        if (k && v) decls[k] = v;
      }
    });
    if (!Object.keys(decls).length) continue;
    prelude.split(',').forEach((selRaw) => {
      let sel = selRaw.trim().toLowerCase();
      if (/^a(:link|:visited)?$/.test(sel)) sel = 'a';
      if (!sel || sel.includes(':')) return;
      const ids = (sel.match(/#/g) || []).length;
      const cls = (sel.match(/\./g) || []).length;
      const tags = (sel.replace(/[.#][\w-]+/g, '').match(/[a-z*]+/gi) || []).length;
      rules.push({ sel, decls, spec: [ids, cls, tags] });
    });
  }
  return rules;
};

const applyDecls = (el, decls) => {
  Object.keys(decls).forEach((k) => {
    if (!el.style.getPropertyValue(k)) el.style.setProperty(k, decls[k]);
  });
};

const inlineLegacyRules = (root) => {
  // 按特异性降序应用，后应用的低特异性规则不会覆盖已内联的高特异性值；
  // 元素原有内联样式最先存在，始终优先（与 CSS 级联一致）
  const rules = collectLegacyRules(legacyCss).sort((x, y) =>
    (y.spec[0] - x.spec[0]) || (y.spec[1] - x.spec[1]) || (y.spec[2] - x.spec[2]));
  const bodyDecls = [];
  rules.forEach((r) => {
    if (r.sel === 'html' || r.sel === 'body') { bodyDecls.push(r.decls); return; }
    let els = null;
    try { els = root.querySelectorAll(r.sel); } catch (e) { return; }
    els.forEach((el) => applyDecls(el, r.decls));
  });
  // body/html 规则作用于顶层元素（Word 导出常以 body 设默认字体）
  if (bodyDecls.length) {
    [...root.children].forEach((child) => bodyDecls.forEach((d) => applyDecls(child, d)));
  }
};

const convertLegacyFonts = (root) => {
  const SZ = ['x-small', 'small', 'medium', 'large', 'x-large', 'xx-large', 'xxx-large'];
  [...root.querySelectorAll('font')].forEach((f) => {
    const span = f.ownerDocument.createElement('span');
    const size = parseInt(f.getAttribute('size') || '', 10);
    if (f.getAttribute('color')) span.style.color = f.getAttribute('color');
    if (f.getAttribute('face')) span.style.fontFamily = f.getAttribute('face');
    if (size >= 1 && size <= 7) span.style.fontSize = SZ[size - 1];
    while (f.firstChild) span.appendChild(f.firstChild);
    f.replaceWith(span);
  });
};

// 块级元素上的字体/颜色属性下沉到文本级 span（编辑器仅在文本节点保留这些样式）
const wrapBlockTextStyles = (root) => {
  root.querySelectorAll('p,div,h1,h2,h3,h4,h5,h6,li,td,th').forEach((block) => {
    const props = {};
    FONT_PROPS.forEach((k) => { const v = block.style.getPropertyValue(k); if (v) props[k] = v; });
    if (!Object.keys(props).length) return;
    const walk = (parent) => {
      [...parent.childNodes].forEach((node) => {
        if (node.nodeType === 3 && node.nodeValue.trim()) {
          const span = parent.ownerDocument.createElement('span');
          Object.keys(props).forEach((k) => span.style.setProperty(k, props[k]));
          parent.replaceChild(span, node);
          span.appendChild(node);
        } else if (node.nodeType === 1 && !/^(P|DIV|H[1-6]|LI|TD|TH|TABLE|TR|TBODY|THEAD)$/.test(node.tagName)) {
          walk(node);
        }
      });
    };
    walk(block);
  });
};

// 无法内联的规则（后代选择器、@ 规则等）净化后限定在编辑区内显示，不污染整页
const scopeLegacyCss = (css, scope) => {
  let out = '';
  let pos = 0;
  while (pos < css.length) {
    const start = css.indexOf('{', pos);
    if (start === -1) { out += css.slice(pos); break; }
    let depth = 1;
    let end = start + 1;
    while (end < css.length && depth > 0) {
      if (css.charAt(end) === '{') depth += 1;
      else if (css.charAt(end) === '}') depth -= 1;
      end += 1;
    }
    const prelude = css.slice(pos, start).trim();
    const body = css.slice(start + 1, depth > 0 ? css.length : end - 1);
    if (prelude.charAt(0) === '@') {
      out += /^@(media|supports|container|layer)\b/i.test(prelude)
        ? prelude + '{' + scopeLegacyCss(body, scope) + '}'
        : prelude + '{' + body + '}';
    } else {
      const scoped = prelude.split(',').map((s) => {
        s = s.trim().replace(/^(html|body)\b/i, '').trim();
        return s ? scope + ' ' + s : scope;
      }).join(', ');
      out += scoped + '{' + body + '}';
    }
    pos = depth > 0 ? css.length : end;
  }
  return out;
};

// 迁移数据损坏修复：修复如“记者2/span>”这类丢失 “<” 的闭合标签
// （自闭合标签 <br/> 前必处于未闭合标签内部，据此区分不误伤）
const repairLegacyTags = (html) => html.replace(/\/(span|p|div|h[1-6]|b|strong|i|em|u|font|td|th|tr|table|li|ol|ul|blockquote|section)>/gi, (m, tag, off) => {
  const before = html.slice(0, off);
  if (before.lastIndexOf('<') > before.lastIndexOf('>')) return m;
  return '</' + tag + '>';
});

// 关键：展开 div/section 包裹层。WangEditor 段落解析器只认 p/h1 等块级元素，
// 迁移数据整体包裹在 <div style="layout-grid"> 内时，内层 p 变嵌套段落，
// 不符合编辑器 schema，规范化时全部样式被剥离——这正是旧稿变纯文本的根因
const unwrapLegacyWrappers = (root) => {
  root.querySelectorAll('div,section,article').forEach((d) => {
    if (d.querySelector('p,div,h1,h2,h3,h4,h5,h6,li,table,ul,ol,blockquote')) {
      d.replaceWith(...d.childNodes);
    }
  });
};

// 旧式 HTML 属性转标准 style（如 <p align=center>）
const convertLegacyAlign = (root) => {
  root.querySelectorAll('[align]').forEach((el) => {
    const v = (el.getAttribute('align') || '').trim().toLowerCase();
    el.removeAttribute('align');
    if (['left', 'center', 'right', 'justify'].includes(v) && !el.style.textAlign) {
      el.style.textAlign = v;
    }
  });
};

// 清理 Word/旧 ASP 导出的垃圾属性，并把 CSS 数值规范化为编辑器认定的形式：
// 16.0pt→16pt（去小数尾零）、剔除换行碎片；空 style 属性移除
const normalizeLegacyStyles = (root) => {
  root.querySelectorAll('[style]').forEach((el) => {
    const cleaned = (el.getAttribute('style') || '')
      .replace(/(layout-grid|tab-stops|mso-[\w-]+)\s*:[^;]*;?/gi, '')
      .replace(/(\d+(?:\.\d*?[1-9])?)\.?\d*(?=%|pt|px|em|rem|cm|mm|pc|in\b)/gi, '$1');
    el.setAttribute('style', cleaned);
    const cssText = el.style.cssText.trim();
    if (cssText) { el.setAttribute('style', cssText); } else { el.removeAttribute('style'); }
  });
};

// 首行缩进：编辑器 indent 仅支持 em，把 pt 缩进按当前字号换算（如 32pt/16pt→2em）
const convertLegacyIndent = (root) => {
  root.querySelectorAll('[style]').forEach((el) => {
    const m = (el.style.textIndent || '').match(/^([\d.]+)pt$/i);
    if (!m) return;
    const fs = parseFloat(el.style.fontSize) || 16;
    const em = Math.round((parseFloat(m[1]) / fs) * 100) / 100;
    if (em > 0) { el.style.textIndent = em + 'em'; }
  });
};

// 空白折叠：删除块级元素之间的纯空白文本节点（编辑器会把顶层空白文本
// 包成空段落），并删除仅含空白/&nbsp; 的占位空段（旧数据靠它们撑行距，
// 编辑器自身已有段落间距，否则双重间距难以阅读）；含图片/表格的不动
const collapseLegacyWhitespace = (root) => {
  const isBlock = (el) => /^(P|DIV|H[1-6]|LI|TABLE|TR|TBODY|THEAD|UL|OL|BLOCKQUOTE|SECTION|ARTICLE|TD|TH)$/.test(el.tagName);
  const walk = (parent) => {
    [...parent.childNodes].forEach((node) => {
      if (node.nodeType === 1) { walk(node); return; }
      if (node.nodeType === 3 && node.nodeValue.trim() === '' && [...parent.children].some(isBlock)) {
        node.remove();
      }
    });
  };
  walk(root);
  root.querySelectorAll('p,div,li').forEach((el) => {
    if (el.querySelector('img,video,audio,iframe,table,hr')) return;
    if ((el.textContent || '').replace(/\u00A0/g, ' ').trim() === '') el.remove();
  });
};

const adaptLegacyHtml = (rawHtml) => {
  const parsed = new DOMParser().parseFromString(repairLegacyTags(rawHtml), 'text/html');
  // 安全清理：正文中的活动内容与外部引用一律剔除
  parsed.querySelectorAll('script,iframe,object,embed,link,meta,base,form').forEach((el) => el.remove());
  let css = '';
  parsed.querySelectorAll('style').forEach((el) => { css += '\n' + el.textContent; el.remove(); });
  legacyCss = sanitizeLegacyCss(css);
  // 先展开包裹层、规范化内联样式，再叠加 <style> 规则（元素内联样式始终优先）
  unwrapLegacyWrappers(parsed.body);
  convertLegacyAlign(parsed.body);
  normalizeLegacyStyles(parsed.body);
  collapseLegacyWhitespace(parsed.body);
  convertLegacyIndent(parsed.body);
  if (legacyCss) inlineLegacyRules(parsed.body);
  convertLegacyFonts(parsed.body);
  wrapBlockTextStyles(parsed.body);
  return parsed.body.innerHTML;
};

const applyLegacyStyle = () => {
  let el = document.getElementById('legacyStyle');
  if (!legacyCss) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement('style');
    el.id = 'legacyStyle';
    document.head.appendChild(el);
  }
  el.textContent = scopeLegacyCss(legacyCss, '#editor-container');
};

const legacyStyleBlock = () => legacyCss ? '<style data-legacy="1">' + legacyCss + '</style>' : '';

const initEditor = () => {
  if (!window.wangEditor) {
    // 脚本可能尚未就绪，稍后重试
    setTimeout(initEditor, 60);
    return;
  }
  // 从隐藏域读取编辑前的既有正文（HTMLEncode 后由浏览器还原为原始 HTML），
  // 迁移旧稿先经样式适配（提取/净化 <style> 并内联化）再交给编辑器解析
  let initialHtml = document.getElementById('InitialContent').value;
  if (initialHtml) { initialHtml = adaptLegacyHtml(initialHtml); applyLegacyStyle(); }
  if (!initialHtml) { initialHtml = '<p><br></p>'; }
  editor = window.wangEditor.createEditor({
    selector: '#editor-container',
    html: initialHtml,
    config: {
      placeholder: '请输入稿件正文...',
      onChange: (e) => { document.getElementById('EditorContent').value = legacyStyleBlock() + e.getHtml(); }
    }
  });
  window.wangEditor.createToolbar({
    editor,
    selector: '#toolbar-container',
    config: {}
  });
  // 初始同步一次，确保隐藏域有内容（含写回的旧稿样式块）
  document.getElementById('EditorContent').value = legacyStyleBlock() + editor.getHtml();

  // 全屏编辑时隐藏固定导航并取消页面顶部留白，避免工具栏被导航遮挡；
  // 退出全屏自动恢复（监视编辑区 class 变化，wangEditor 全屏会挂 w-e-full-screen-container）
  const editorArea = document.querySelector('.editor-area');
  if (window.MutationObserver && editorArea) {
    const fsObserver = new MutationObserver(() => {
      const fs = !!editorArea.querySelector('.w-e-full-screen-container');
      document.body.classList.toggle('editor-fullscreen', fs);
      const nav = document.querySelector('.navbar');
      if (nav) { nav.style.display = fs ? 'none' : ''; }
    });
    fsObserver.observe(editorArea, { subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
  }
};

// —— 会话保活与过期友好引导 ——
// 长时间撰写期间每 10 分钟轻量触摸一次会话（ASP 默认闲置约 20 分钟即过期），
// 从根源上避免“写到一半被意外登出”；若会话因服务器重启等原因失效，
// 顶部常驻提示条引导“新窗口重登”——重登后本页无需刷新即可继续保存。
let sessionAlive = true;
const checkSessionNow = async () => {
  try {
    const res = await fetch('keepalive.asp', { headers: { 'Accept': 'application/json' } });
    if (!res.ok) { return; }
    const d = await res.json();
    setSessionAlive(!!d.ok);
  } catch (e) { /* 网络/服务暂不可达：不误判状态，等待下一轮 */ }
};
const setSessionAlive = (ok) => {
  if (sessionAlive === ok) { return; }
  sessionAlive = ok;
  let b = document.getElementById('sessExpiredBanner');
  if (!b) {
    b = document.createElement('div');
    b.id = 'sessExpiredBanner';
    b.className = 'notification is-warning sess-banner';
    b.innerHTML = '<span>登录状态已过期：在新窗口重新登录后，<b>无需刷新本页</b>即可继续编辑与保存。</span>' +
      '<span class="sess-banner-actions">' +
      '<button type="button" class="button is-small is-warning" id="sessReLogin">新窗口重新登录</button>' +
      '<button type="button" class="button is-small is-light" id="sessCheckBack">我已重新登录，继续编辑</button>' +
      '</span>';
    document.body.appendChild(b);
    document.getElementById('sessReLogin').addEventListener('click', () => { window.open('login.asp', '_blank'); });
    document.getElementById('sessCheckBack').addEventListener('click', checkSessionNow);
  }
  b.style.display = ok ? 'none' : 'flex';
};
setInterval(checkSessionNow, 10 * 60 * 1000);
window.addEventListener('DOMContentLoaded', checkSessionNow);

const doSubmit = (e) => {
  const titleInput = document.getElementById('DocTitle');
  if (titleInput.value === '') {
    e.preventDefault();
    uiToast('标题不可为空', 'is-danger');
    titleInput.focus();
    return;
  }
  if (!sessionAlive) {
    // 会话已失效（保活探针发现）：拦截提交避免登出丢稿，
    // 引导新窗口重登——登录后本页 Cookie 即恢复，无需刷新可继续保存
    e.preventDefault();
    uiConfirm('登录状态已过期，直接保存将丢失本页内容。\n\n点击「确认」在新窗口重新登录；登录成功后无需刷新本页即可再次保存。').then((ok) => {
      if (ok) {
        window.open('login.asp', '_blank');
        checkSessionNow();
      }
    });
    return;
  }
  if (!editor) {
    // 编辑器未初始化（CDN 未就绪等）：阻止提交，避免静默保存空正文
    e.preventDefault();
    uiToast('编辑器尚未加载完成，请稍候再保存', 'is-danger');
    return;
  }
  document.getElementById('EditorContent').value = legacyStyleBlock() + editor.getHtml();
  showPageLoading('正在保存稿件…');
};

window.addEventListener('DOMContentLoaded', initEditor);

// —— 标签选择器：搜索关键字 + 点选加入，选中区徽章可点 × 移除 ——
// 全站标签/已选ID由隐藏域以 JSON 传入（JSON.parse 解析）；隐藏域 tagid 随选中态同步
const TAG_DATA = JSON.parse(`[${document.getElementById('tagData').value}]`);
const TAG_SEL = JSON.parse(`[${document.getElementById('tagSelData').value}]`);
let tagSel = [...TAG_SEL];
// 默认候选：最近加入的 5 个标签（id 越大创建越晚），避免标签膨胀后候选项过长
const TAG_RECENT = 5;
let tagExpanded = false;

const tagById = (id) => TAG_DATA.find((t) => t.id === id) || null;
const isSelected = (id) => tagSel.includes(id);

const renderTagSel = () => {
  const box = document.getElementById('tagSelBox');
  box.innerHTML = '';
  for (const id of tagSel) {
    const t = tagById(id);
    if (!t) { continue; }
    const chip = document.createElement('span');
    chip.className = 'tag-chip';
    chip.style.background = t.color;
    chip.textContent = t.name;
    const x = document.createElement('a');
    x.href = 'javascript:void(0)';
    x.className = 'tag-x';
    x.title = '移除';
    x.textContent = '×';
    x.onclick = () => removeTag(t.id);
    chip.appendChild(x);
    box.appendChild(chip);
    // 隐藏域随选中态同步，保存时随表单提交
    const hid = document.createElement('input');
    hid.type = 'hidden';
    hid.name = 'tagid';
    hid.value = t.id;
    box.appendChild(hid);
  }
};

const removeTag = (id) => {
  tagSel = tagSel.filter((x) => x !== id);
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
};

const addTag = (id) => {
  tagSel.push(id);
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
};

const renderTagList = (kwRaw) => {
  const list = document.getElementById('tagList');
  list.innerHTML = '';
  const kw = (kwRaw || '').toLowerCase();
  const unselected = TAG_DATA.filter((t) => !isSelected(t.id));
  let items;
  if (kw !== '') {
    // 搜索：在全站标签中匹配（不受默认 5 个限制）
    items = unselected.filter((t) => t.name.toLowerCase().includes(kw));
  } else if (tagExpanded) {
    items = unselected;
  } else {
    // 默认候选：最近加入的 5 个标签，避免标签膨胀后候选项过长
    items = [...unselected].sort((a, b) => b.id - a.id).slice(0, TAG_RECENT);
  }
  for (const t of items) {
    const chip = document.createElement('span');
    chip.className = 'tag-opt';
    chip.style.background = t.color;
    chip.title = '点击加入';
    chip.textContent = t.name;
    chip.onclick = () => addTag(t.id);
    list.appendChild(chip);
  }
  // 展开按钮：仅在无搜索关键字且未选标签数超过默认展示数时出现
  const toggle = document.getElementById('tagToggle');
  if (kw === '' && unselected.length > items.length) {
    toggle.style.display = '';
    toggle.value = tagExpanded ? '收起' : '展开全部';
  } else {
    toggle.style.display = 'none';
  }
};

const toggleTagList = () => {
  tagExpanded = !tagExpanded;
  renderTagList(document.getElementById('tagSearch').value);
};

const tagSearchInput = document.getElementById('tagSearch');
if (tagSearchInput) {
  tagSearchInput.oninput = (e) => renderTagList(e.target.value);
  renderTagSel();
  renderTagList('');
}

// HTML 转义（用于打印页的标题等纯文本输出）
const escHtml = (s) => String(s)
  .replaceAll('&', '&amp;')
  .replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;');

// 打印稿件：将编辑器内容（含格式）连同稿件头信息写入打印窗口，
// 按 A4 纸质稿排版（宋体、2 倍行距、段首缩进），调用浏览器原生打印，
// 供播音员准备纸质稿件。打印窗口保留打开，便于打印前预览、打印后关闭。
const printDoc = () => {
  if (!editor) {
    uiToast('编辑器尚未加载完成，请稍候再打印', 'is-danger');
    return;
  }
  const title = document.getElementById('DocTitle').value || '未命名稿件';
  const reporter = document.getElementById('ReporterName').value || '';
  const typeName = document.getElementById('docTypeVal').value === '1' ? '新媒稿件' : '全平台（电视）稿件';
  const submitTime = document.getElementById('docSubmitTime').value;
  const modName = document.getElementById('modderNameVal').value;
  const modTime = document.getElementById('modTimeVal').value;
  const body = editor.getHtml();

  // 所选专栏（标签）列表：输出到打印页标题上方
  const tagLine = tagSel
    .map((id) => tagById(id))
    .filter((t) => t)
    .map((t) => `<span class="p-tag" style="background:${escHtml(t.color)}">${escHtml(t.name)}</span>`)
    .join('');

  const w = window.open('', '_blank');
  if (!w) {
    uiToast('浏览器拦截了打印窗口，请允许弹出窗口后重试', 'is-warning');
    return;
  }
  const pdoc = w.document;
  pdoc.open();
  pdoc.write(`<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escHtml(title)}</title>`);
  pdoc.write(`<style>
@page { size: A4; margin: 2cm; }
body { font-family: SimSun, "Microsoft YaHei", serif; font-size: 14pt; line-height: 2; color: #000; margin: 0; padding: 0 1cm; }
.doc-head { text-align: left; font-size: 10.5pt; border-bottom: 1px solid #999; padding-bottom: 4px; margin-bottom: 10px; }
.doc-head .hline { margin: 0 0 2px; }
.doc-head .hmeta { display: flex; flex-wrap: wrap; }
.doc-head .hmeta > span { flex: 1 1 46%; min-width: 0; }
.doc-head .hlabel { color: #555; margin-right: 4px; }
.doc-head .htitle { font-size: 12pt; font-weight: bold; margin-left: 18px; }
.doc-body img { max-width: 100%; }
.doc-body p { margin: 0 0 4px; text-indent: 2em; }
.doc-body table { border-collapse: collapse; }
.doc-body table td, .doc-body table th { border: 1px solid #000; padding: 4px 8px; }
.p-tag { display: inline-block; border: 1px solid #999; border-radius: 3px; padding: 0 6px; margin: 0 4px 2px 0; }
.hint-bar { font-size: 9pt; color: #888; text-align: center; padding: 6px 0; border-bottom: 1px dashed #ccc; margin-bottom: 16px; }
@media print { .hint-bar { display: none; } }
</style>`);
  // 旧稿遗留样式：限定在正文容器内注入打印窗口，还原原始排版
  if (legacyCss) { pdoc.write('<style>' + scopeLegacyCss(legacyCss, '.doc-body') + '</style>'); }
  pdoc.write('</head><body>');
  pdoc.write('<div class="hint-bar">打印完成后可直接关闭本窗口</div>');
  // 紧凑标头（两行 + 条件行）：标题通栏 → 提交/审核双列同行 → 专栏仅在选择时出现
  pdoc.write('<div class="doc-head">');
  pdoc.write(`<div class="hline"><span class="hlabel">${escHtml(typeName)}</span><span class="htitle">${escHtml(title)}</span></div>`);
  pdoc.write(`<div class="hline hmeta"><span><span class="hlabel">提交：</span>${escHtml(reporter)}${submitTime !== '' ? `　${escHtml(submitTime)}` : ''}</span><span><span class="hlabel">审核：</span>${modName !== '' ? `${escHtml(modName)}${modTime !== '' ? `　${escHtml(modTime)}` : ''}` : '未审'}</span></div>`);
  if (tagLine !== '') {
    pdoc.write(`<div class="hline"><span class="hlabel">专栏：</span>${tagLine}</div>`);
  }
  pdoc.write('</div>');
  pdoc.write(`<div class="doc-body">${body}</div>`);
  // 资源（图片等）加载完成后再弹出打印对话框；注意转义 script 结束标签防止外层脚本被截断
  pdoc.write(`<script>window.onload = () => { window.focus(); window.print(); };<\/script>`);
  pdoc.write('</body></html>');
  pdoc.close();
};

// 返回稿件列表（弹窗模式先关闭本窗口；其余直接回列表）
const returnToList = () => {
  if (window.opener && !window.opener.closed) {
    window.close();
    setTimeout(() => window.location.replace('gjgl.asp'), 0);
    return;
  }
  window.location.replace('gjgl.asp');
};
</script>
</body>
</html>
 