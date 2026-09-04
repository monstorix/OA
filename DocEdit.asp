<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<%
' 稿件编辑页
' 编辑器：WangEditor-Next（标准 JS 版本），正文以 HTML 形式存入 doc.DocContent。
' 旧版 WebOffice ActiveX 控件已彻底移除。
If Session("jb") = "" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim id, docTitle, docReporter, docReporterName, docGjdata, docContent
Dim docType, docSubmit
Dim docStatus, docStatusText, docModder, docModderName, docModtime
Dim docTagMap, rsAllTags, hasTags, tagJs, tagSelJs
Dim strSql, rs, rs1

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

' JS 字符串字面量转义（\ 与 " 加倍，剔除换行），用于向内联脚本输出数据
Function JsStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, """", "\""")
    t = Replace(t, Chr(13), "")
    t = Replace(t, Chr(10), "")
    JsStr = """" & t & """"
End Function

id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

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
        rs.Close
        Set rs = Nothing
        Response.Write "未发现指定记录"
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

' 提交时间规范化为 yyyy-mm-dd（格式同播出时间），空值保持为空
If IsDate(docSubmit) Then
    docSubmit = Left(docSubmit, 10)
Else
    docSubmit = ""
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
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>编辑稿件</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.3.0/dist/css/style.css">
<style>
/* 编辑器与标签选择器的少量定制样式（Bulma 未覆盖部分） */
#toolbar-container { border: 1px solid #ccc; border-bottom: 0; border-radius: 4px 4px 0 0; }
#editor-container { border: 1px solid #ccc; min-height: 420px; border-radius: 0 0 4px 4px; background: #fff; }
.tag-sel { display: block; }
.tag-chip, .tag-opt {
  display: inline-block;
  height: 24px;
  line-height: 22px;
  padding: 0 8px;
  margin: 2px 4px 2px 0;
  border: 1px solid rgba(0, 0, 0, .25);
  border-radius: 4px;
  font-size: .8rem;
  box-sizing: border-box;
  vertical-align: middle;
  white-space: nowrap;
}
.tag-chip .tag-x { margin-left: 5px; color: #C00; text-decoration: none; font-weight: bold; }
.tag-opt { cursor: pointer; }
.tag-opt:hover { outline: 2px solid #485fc7; }
.tag-list { display: inline-block; }
</style>
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">编辑稿件</h1>
    <form name="myform" action="savedoc.asp?id=<%=id%>" method="post" onsubmit="return doSubmit();">
      <div class="box">
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label" for="DocTitle">标题</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <input class="input" type="text" id="DocTitle" name="DocTitle" maxlength="100" value="<%=Server.HTMLEncode(docTitle)%>">
          </div></div></div>
        </div>
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label">稿件类型</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <label class="radio"><input type="radio" name="doctype" value="0"<%If docType = 0 Then%> checked<%End If%>>全平台（电视）稿件</label>
            <label class="radio"><input type="radio" name="doctype" value="1"<%If docType = 1 Then%> checked<%End If%>>新媒稿件</label>
          </div></div></div>
        </div>
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label" for="gjdata">播出时间</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <input class="input" type="date" id="gjdata" name="gjdata" value="<%=Server.HTMLEncode(docGjdata)%>" style="width:auto;">
          </div></div></div>
        </div>
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label" for="ReporterName">记者</label></div>
          <div class="field-body"><div class="field"><div class="control">
            <input type="hidden" name="Reporter" value="<%=docReporter%>">
            <input class="input" type="text" id="ReporterName" name="ReporterName" readonly value="<%=Server.HTMLEncode(docReporterName)%>" style="width:auto;max-width:16em;">
          </div></div></div>
        </div>
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label" for="status">审稿状态</label></div>
          <div class="field-body"><div class="field"><div class="control is-flex is-align-items-center">
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
            <div class="select is-small"><select id="status" name="status">
              <option value="0"<%If docStatus = 0 Then%> selected<%End If%>>未审</option>
              <option value="1"<%If docStatus = 1 Then%> selected<%End If%>>通过</option>
              <option value="2"<%If docStatus = 2 Then%> selected<%End If%>>不通过</option>
            </select></div>
<%End If%>
            <span class="ml-3">当前：<span class="tag <%If docStatus = 1 Then%>is-success<%ElseIf docStatus = 2 Then%>is-danger<%Else%>is-warning is-light<%End If%>"><%=docStatusText%></span><%If docModderName <> "" Then%>　审稿人：<%=Server.HTMLEncode(docModderName)%><%If docModtime <> "" Then%>（<%=Server.HTMLEncode(docModtime)%>）<%End If%><%End If%></span>
          </div></div></div>
        </div>
        <div class="field is-horizontal">
          <div class="field-label is-normal"><label class="label">标签</label></div>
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
%>
            <input type="hidden" id="tagData" value="<%=Server.HTMLEncode(tagJs)%>">
            <input type="hidden" id="tagSelData" value="<%=tagSelJs%>">
<%If Not hasTags Then%>
            <span class="has-text-grey is-size-7">暂无可选标签，可由编辑在「标签管理」中创建</span>
<%End If%>
          </div></div></div>
        </div>
        <input type="hidden" id="docTypeVal" value="<%=docType%>">
        <input type="hidden" id="docSubmitTime" value="<%=Server.HTMLEncode(docSubmit)%>">
        <input type="hidden" id="modderNameVal" value="<%=Server.HTMLEncode(docModderName)%>">
        <input type="hidden" id="modTimeVal" value="<%=Server.HTMLEncode(docModtime)%>">
      </div>

      <div class="field is-grouped">
        <div class="control"><button class="button is-primary" type="submit">保存到服务器</button></div>
        <div class="control"><button class="button" type="button" onclick="printDoc();">打 印</button></div>
        <div class="control"><button class="button is-light" type="button" onclick="returnToList();">返 回</button></div>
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

<footer class="footer"><div class="content has-text-centered">2026 融媒体中心</div></footer>
<script src="https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@6.3.0/dist/index.js"></script>
<script>
var editor = null;

function initEditor() {
  if (!window.wangEditor) {
    // 脚本可能尚未就绪，稍后重试
    setTimeout(initEditor, 60);
    return;
  }
  var E = window.wangEditor;
  // 从隐藏域读取编辑前的既有正文（HTMLEncode 后由浏览器还原为原始 HTML）
  var initialHtml = document.getElementById('InitialContent').value;
  if (!initialHtml) { initialHtml = '<p><br></p>'; }
  editor = E.createEditor({
    selector: '#editor-container',
    html: initialHtml,
    config: {
      placeholder: '请输入稿件正文...',
      onChange: function (e) {
        document.getElementById('EditorContent').value = e.getHtml();
      }
    }
  });
  E.createToolbar({
    editor: editor,
    selector: '#toolbar-container',
    config: {}
  });
  // 初始同步一次，确保隐藏域有内容
  document.getElementById('EditorContent').value = editor.getHtml();
}

function doSubmit() {
  if (myform.DocTitle.value === '') {
    alert('标题不可为空');
    myform.DocTitle.focus();
    return false;
  }
  if (editor) {
    document.getElementById('EditorContent').value = editor.getHtml();
  } else {
    // 编辑器未初始化（CDN 未就绪等）：阻止提交，避免静默保存空正文
    alert('编辑器尚未加载完成，请稍候再保存');
    return false;
  }
  return true;
}

if (window.addEventListener) {
  window.addEventListener('DOMContentLoaded', initEditor);
} else if (window.attachEvent) {
  window.attachEvent('onload', initEditor);
}

// —— 标签选择器：搜索关键字 + 点选加入，选中区徽章可点 × 移除 ——
// 全站标签/已选ID由隐藏域以 JSON 传入（JSON.parse 解析）；隐藏域 tagid 随选中态同步
var TAG_DATA = JSON.parse('[' + document.getElementById('tagData').value + ']');
var TAG_SEL = JSON.parse('[' + document.getElementById('tagSelData').value + ']');
var tagSel = TAG_SEL.slice();

function tagById(id) {
  for (var i = 0; i < TAG_DATA.length; i++) {
    if (TAG_DATA[i].id === id) { return TAG_DATA[i]; }
  }
  return null;
}

function renderTagSel() {
  var box = document.getElementById('tagSelBox');
  box.innerHTML = '';
  for (var i = 0; i < tagSel.length; i++) {
    var t = tagById(tagSel[i]);
    if (!t) { continue; }
    var chip = document.createElement('span');
    chip.className = 'tag-chip';
    chip.style.background = t.color;
    chip.appendChild(document.createTextNode(t.name));
    var x = document.createElement('a');
    x.href = 'javascript:void(0)';
    x.className = 'tag-x';
    x.title = '移除';
    x.appendChild(document.createTextNode('×'));
    x.onclick = (function (id) { return function () { removeTag(id); }; })(t.id);
    chip.appendChild(x);
    box.appendChild(chip);
    // 隐藏域随选中态同步，保存时随表单提交
    var hid = document.createElement('input');
    hid.type = 'hidden';
    hid.name = 'tagid';
    hid.value = t.id;
    box.appendChild(hid);
  }
}

function removeTag(id) {
  var out = [];
  for (var i = 0; i < tagSel.length; i++) {
    if (tagSel[i] !== id) { out.push(tagSel[i]); }
  }
  tagSel = out;
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
}

function isSelected(id) {
  for (var j = 0; j < tagSel.length; j++) {
    if (tagSel[j] === id) { return true; }
  }
  return false;
}

// 默认候选：最近加入的 5 个标签（id 越大创建越晚），避免标签膨胀后候选项过长
var TAG_RECENT = 5;
var tagExpanded = false;

function recentCandidates() {
  var sorted = TAG_DATA.slice().sort(function (a, b) { return b.id - a.id; });
  var out = [];
  for (var i = 0; i < sorted.length && out.length < TAG_RECENT; i++) {
    if (!isSelected(sorted[i].id)) { out.push(sorted[i]); }
  }
  return out;
}

function toggleTagList() {
  tagExpanded = !tagExpanded;
  renderTagList(document.getElementById('tagSearch').value);
}

function renderTagList(kw) {
  var list = document.getElementById('tagList');
  list.innerHTML = '';
  kw = (kw || '').toLowerCase();

  var items = [];
  var unselected = 0;
  for (var i = 0; i < TAG_DATA.length; i++) {
    if (isSelected(TAG_DATA[i].id)) { continue; }
    unselected++;
    if (kw !== '') {
      // 搜索：在全站标签中匹配（不受默认 5 个限制）
      if (TAG_DATA[i].name.toLowerCase().indexOf(kw) !== -1) { items.push(TAG_DATA[i]); }
    } else if (tagExpanded) {
      items.push(TAG_DATA[i]);
    }
  }
  if (kw === '' && !tagExpanded) { items = recentCandidates(); }

  for (var m = 0; m < items.length; m++) {
    var chip = document.createElement('span');
    chip.className = 'tag-opt';
    chip.style.background = items[m].color;
    chip.title = '点击加入';
    chip.appendChild(document.createTextNode(items[m].name));
    chip.onclick = (function (id) { return function () { addTag(id); }; })(items[m].id);
    list.appendChild(chip);
  }

  // 展开按钮：仅在无搜索关键字且未选标签数超过默认展示数时出现
  var toggle = document.getElementById('tagToggle');
  if (kw === '' && unselected > items.length) {
    toggle.style.display = '';
    toggle.value = tagExpanded ? '收起' : '展开全部';
  } else {
    toggle.style.display = 'none';
  }
}

function addTag(id) {
  tagSel.push(id);
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
}

if (document.getElementById('tagSearch')) {
  document.getElementById('tagSearch').oninput = function () { renderTagList(this.value); };
  renderTagSel();
  renderTagList('');
}

// HTML 转义（用于打印页的标题等纯文本输出）
function escHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// 打印稿件：将编辑器内容（含格式）连同稿件头信息写入打印窗口，
// 按 A4 纸质稿排版（宋体、2 倍行距、段首缩进），调用浏览器原生打印，
// 供播音员准备纸质稿件。打印窗口保留打开，便于打印前预览、打印后关闭。
function printDoc() {
  if (!editor) {
    alert('编辑器尚未加载完成，请稍候再打印');
    return;
  }
  var title = document.getElementById('DocTitle').value || '未命名稿件';
  var reporter = document.getElementById('ReporterName').value || '';
  var typeName = (document.getElementById('docTypeVal').value === '1') ? '新媒稿件' : '全平台（电视）稿件';
  var submitTime = document.getElementById('docSubmitTime').value;
  var modName = document.getElementById('modderNameVal').value;
  var modTime = document.getElementById('modTimeVal').value;
  var body = editor.getHtml();

  // 所选专栏（标签）列表：输出到打印页标题上方
  var tagLine = '';
  for (var i = 0; i < tagSel.length; i++) {
    var tg = tagById(tagSel[i]);
    if (tg) {
      tagLine += '<span class="p-tag" style="background:' + escHtml(tg.color) + '">' + escHtml(tg.name) + '</span>';
    }
  }

  var w = window.open('', '_blank');
  if (!w) {
    alert('浏览器拦截了打印窗口，请允许弹出窗口后重试');
    return;
  }
  var doc = w.document;
  doc.open();
  doc.write('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>' + escHtml(title) + '</title>');
  doc.write('<style>' +
    '@page { size: A4; margin: 2cm; }' +
    'body { font-family: SimSun, "Microsoft YaHei", serif; font-size: 14pt; line-height: 2; color: #000; margin: 0; padding: 0 1cm; }' +
    '.doc-head { text-align: left; font-size: 10.5pt; border-bottom: 1px solid #999; padding-bottom: 6px; margin-bottom: 14px; }' +
    '.doc-head .hline { margin: 0 0 2px; }' +
    '.doc-head .hlabel { color: #555; margin-right: 4px; }' +
    '.doc-head .htitle { font-size: 12pt; font-weight: bold; margin-left: 18px; }' +
    '.doc-body img { max-width: 100%; }' +
    '.doc-body p { margin: 0 0 4px; text-indent: 2em; }' +
    '.doc-body table { border-collapse: collapse; }' +
    '.doc-body table td, .doc-body table th { border: 1px solid #000; padding: 4px 8px; }' +
    '.p-tag { display: inline-block; border: 1px solid #999; border-radius: 3px; padding: 0 6px; margin: 0 4px 2px 0; }' +
    '.hint-bar { font-size: 9pt; color: #888; text-align: center; padding: 6px 0; border-bottom: 1px dashed #ccc; margin-bottom: 16px; }' +
    '@media print { .hint-bar { display: none; } }' +
    '</style></head><body>');
  doc.write('<div class="hint-bar">打印完成后可直接关闭本窗口</div>');
  // 紧凑邮件头（左对齐）：标签 / 类型+标题 / 提交人与时间 / 审核人与时间
  doc.write('<div class="doc-head">');
  if (tagLine !== '') {
    doc.write('<div class="hline"><span class="hlabel">专栏：</span>' + tagLine + '</div>');
  }
  doc.write('<div class="hline"><span class="hlabel">' + escHtml(typeName) + '</span><span class="htitle">' + escHtml(title) + '</span></div>');
  doc.write('<div class="hline"><span class="hlabel">提交：</span>' + escHtml(reporter) + (submitTime !== '' ? '　' + escHtml(submitTime) : '') + '</div>');
  doc.write('<div class="hline"><span class="hlabel">审核：</span>' + (modName !== '' ? escHtml(modName) + (modTime !== '' ? '　' + escHtml(modTime) : '') : '未审') + '</div>');
  doc.write('</div>');
  doc.write('<div class="doc-body">' + body + '</div>');
  // 资源（图片等）加载完成后再弹出打印对话框；注意拆分 script 结束标签防止外层脚本被截断
  doc.write('<scr' + 'ipt>window.onload = function () { window.focus(); window.print(); };<\/scr' + 'ipt>');
  doc.write('</body></html>');
  doc.close();
}

// 返回稿件列表（弹窗模式先关闭本窗口；其余直接回列表）
function returnToList() {
  if (window.opener && !window.opener.closed) {
    window.close();
    setTimeout(function () { window.location.replace('gjgl.asp'); }, 0);
    return;
  }
  window.location.replace('gjgl.asp');
}
</script>
</body>
</html>
