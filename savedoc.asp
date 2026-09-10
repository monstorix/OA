<%@ Language=VBScript %>
<!--#include file="./conn.asp"-->
<!--#include file="./idalloc.asp"-->
<%
' 保存稿件到数据库
' 编辑器为 WangEditor-Next：正文以 HTML 形式经普通表单提交，存入 doc.DocContent。
'
' 【SQL 转义避免机制（v2）】
' 之前的 ADODB.Command ? 参数化方案在本机旧版 MyODBC 驱动（连接串 Driver=MySQL，
' 3.51 系 ANSI 驱动）下无法正确绑定参数——带 ? 的 SQL 原文被直接下发 MySQL，
' 产生语法错误。故改用对本驱动确定可行的拼接方案，并以两道机制杜绝转义问题：
'   1. 所有文本值一律经 SqlStr() 统一转义并入参：
'      反斜杠 \ → \\（MySQL 的 \ 是转义字符，WangEditor HTML 中可能出现）、
'      单引号 ' → ''（引号加倍在 MySQL 任何 SQL 模式下均合法）、剔除 NUL；
'   2. 每个值由 SqlStr()/SqlInt() 恰好包一次引号，从结构上杜绝
'      手工拼引号时的配对失误（旧代码因此产生过游离引号导致 SQL 语法错误）。
Dim id, strSql, nextId, gjdataVal, errDesc
Dim docTitle, docReporter, docGjdata, editorContent
Dim docStatus, docType
Dim docIdForTags, tagVals, k, tagIdVal
Dim rsOwnW, ownUidW

' —— SQL 字面量安全化函数：本页所有写库值必须经此二者入参 ——
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")   ' MySQL 字符串中 \ 为转义字符，必须先行加倍
    t = Replace(t, "'", "''")   ' 单引号加倍（'' 在 MySQL 任何 sql_mode 下均合法）
    t = Replace(t, Chr(0), "") ' NUL 字节会截断 C 字符串层的 SQL
    SqlStr = "'" & t & "'"
End Function

Function SqlInt(ByVal v)
    If IsNumeric(v & "") And (v & "") <> "" Then
        SqlInt = CLng(v)
    Else
        SqlInt = 0
    End If
End Function

id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

conn.CommandTimeout = 120

' —— 读取表单：只做类型规范化；引号/反斜杠转义统一由 SqlStr() 负责 ——
' 文号（DocID）与栏目（lanmu）为其他部门用例，已停用，不再写入
docTitle     = Trim(Request.Form("DocTitle") & "")
' doc.Reporter 为 Int，登记记者的用户ID（关联 oauser.id）
docReporter  = Trim(Request.Form("Reporter") & "")
docGjdata    = Trim(Request.Form("gjdata") & "")
' 播出时间校验：仅接受合法日期值；空串/非法值不写入该列
' （空串写入会触发 MySQL "Incorrect date value"）
If docGjdata <> "" And Not IsDate(docGjdata) Then docGjdata = ""
' 稿件类型：type 0=全平台（电视） 1=新媒；
' 仅当表单携带 doctype 字段时才更新（缺省不动原值，防其他客户端提交时误重置）
' （兼容写法：不用 .Count 属性——AxonASP 对缺失字段取值后调用 .Count 会抛
'   "Object required"，与 IIS 行为不同；字段缺失与字段为空在此场景语义等价）
If Trim(Request.Form("doctype") & "") <> "" Then
    docType = Trim(Request.Form("doctype") & "")
    If docType <> "1" Then docType = "0"
Else
    docType = ""
End If
' HTML 正文不做 Trim；转义在拼接时经 SqlStr() 完成
editorContent = Request.Form("EditorContent") & ""

' 审稿状态：仅编辑/管理员提交时生效（记者表单无该字段，保持原状态不动）；
' status 0=未审 1=通过 2=不通过，modder 写当前登录用户ID，modtime 写操作日期（yyyy-mm-dd）
docStatus = Trim(Request.Form("status") & "")
If docStatus <> "0" And docStatus <> "1" And docStatus <> "2" Then docStatus = ""
If Session("jb") <> "bj" And Session("jb") <> "admin" Then docStatus = ""

errDesc = ""

' —— 归属校验（写端）：记者仅能更新自己登记的稿件，防止构造请求覆盖他人稿件 ——
If id <> 0 And Session("jb") <> "bj" And Session("jb") <> "admin" Then
    ownUidW = Session("user_id") & ""
    If Not IsNumeric(ownUidW) Then ownUidW = "0"
    Set rsOwnW = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE id=" & SqlInt(id) & " AND Reporter=" & SqlInt(ownUidW))
    If CLng(rsOwnW("cnt") & "") = 0 Then errDesc = "无权限修改该稿件：记者仅能编辑自己登记的稿件"
    rsOwnW.Close
    Set rsOwnW = Nothing
End If

On Error Resume Next

If errDesc = "" Then
If id <> 0 Then
    ' 更新（播出时间留空/非法时不更新该列，保留数据库原值）
    strSql = "UPDATE doc SET DocTitle=" & SqlStr(docTitle) & _
             ", Reporter=" & SqlInt(docReporter)
    If docGjdata <> "" Then strSql = strSql & ", gjdata=" & SqlStr(docGjdata)
    strSql = strSql & ", DocContent=" & SqlStr(editorContent)
    If docType <> "" Then strSql = strSql & ", type=" & SqlInt(docType)
    If docStatus <> "" Then
        strSql = strSql & ", status=" & docStatus & _
                 ", modder=" & SqlInt(Session("user_id")) & _
                 ", modtime=" & SqlStr(Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2))
    End If
    strSql = strSql & " WHERE id=" & SqlInt(id)
    conn.Execute strSql
Else
    ' doc.id 现为 AUTO_INCREMENT，但保留 NextFreeId 显式分配：
    ' 优先填复删除产生的 ID 断层（显式指定 id 不会推进自增游标之外产生空洞，
    ' MySQL 会自动把游标抬到 MAX(id)+1），行为与历史数据一致
    nextId = NextFreeId(conn, "doc", "", "")

    ' 新建：播出时间留空时写入 NULL
    If docGjdata = "" Then
        gjdataVal = "NULL"
    Else
        gjdataVal = SqlStr(docGjdata)
    End If

    ' 新建稿件一律未审（status=0）；modder/modtime 由后续审稿写入；
    ' 稿件类型取表单单选（默认电视 type=0）
    If docType = "" Then docType = "0"
    strSql = "INSERT INTO doc (id, DocTitle, Docdata, Reporter, gjdata, DocContent, status, type) VALUES (" & _
             SqlInt(nextId) & ", " & SqlStr(docTitle) & ", Now(), " & SqlInt(docReporter) & _
             ", " & gjdataVal & ", " & SqlStr(editorContent) & ", 0, " & SqlInt(docType) & ")"
    conn.Execute strSql
End If
End If

' —— 标签同步：doc_tags 先删后插（一篇稿件可挂多个标签，也可清空全部）——
' tagid 为复选框多值集合（逗号分隔），逐项做数字校验后写入；
' 仅在稿件写入成功（errDesc 为空）时执行，避免更新失败时误清原有标签关联
If errDesc = "" Then
If id <> 0 Then
    docIdForTags = id
Else
    docIdForTags = nextId
End If
conn.Execute "DELETE FROM doc_tags WHERE doc_id=" & SqlInt(docIdForTags)
tagVals = Split(Request.Form("tagid") & "", ",")
For k = 0 To UBound(tagVals)
    tagIdVal = Trim(tagVals(k))
    If tagIdVal <> "" And IsNumeric(tagIdVal) Then
        conn.Execute "INSERT INTO doc_tags (doc_id, tags_id) VALUES (" & SqlInt(docIdForTags) & ", " & CLng(tagIdVal) & ")"
    End If
Next
End If   ' If errDesc = "" Then（标签同步门卫）

If Err.Number <> 0 Then errDesc = Err.Description
On Error GoTo 0

conn.Close
Set conn = Nothing

' —— 写入失败：给出可返回编辑页（保留已填内容）的错误提示，而非裸 SQL 报错 ——
If errDesc <> "" Then
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>保存失败</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-danger">
      <div class="message-header">保存失败</div>
      <div class="message-body">稿件写入数据库时发生错误，内容尚未保存。<br><span class="is-size-7 has-text-grey"><%=Server.HTMLEncode(errDesc)%></span></div>
    </div>
    <div class="buttons">
      <button class="button" onclick="window.history.back();">返回编辑（保留已填内容）</button>
      <a class="button is-light" href="gjgl.asp">返回列表</a>
    </div>
  </div>
</section>
<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
<%
    Response.End
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>保存成功</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-success">
      <div class="message-header">保存成功</div>
      <div class="message-body">稿件已写入数据库，正在返回稿件列表……</div>
    </div>
  </div>
</section>
<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
<script>
// 返回稿件列表：弹窗模式先刷新列表窗口并关闭本窗口，其余直接回列表
const goBackAfterSave = () => {
  if (window.opener && !window.opener.closed) {
    try { window.opener.location.reload(); } catch (e) { /* 跨域等忽略 */ }
    window.close();
    setTimeout(() => window.location.replace('gjgl.asp'), 0);
    return;
  }
  window.location.replace('gjgl.asp');
};
goBackAfterSave();
</script>
</body>
</html>
