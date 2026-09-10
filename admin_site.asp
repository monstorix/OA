<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<%
' admin_site.asp — 管理中心 · 站点信息（仅管理员）
' 板块一：站点名称修改 —— 改写 siteinfo.asp 中的 SITE_NAME 常量
'         （nav.asp/login.asp 包含该常量，改写后立即生效）
' 板块二：数据库连接信息修改 —— 表单收集 Server/Port/Database/Uid/Pwd，
'         先用新连接串真实打开一次连接（测试不过不改任何文件），
'         测试通过后备份并改写 conn.asp。留空密码表示沿用现有密码。
' 安全机制：
'   * 写入值统一校验：禁止 CR/LF、双引号与 ASP 定界符（杜绝切断脚本块
'     或连接串字面量），规则简单可靠；
'   * 所有被改写文件先备份为 原名.bak.asp（.asp 扩展保证备份文件只会被
'    当作脚本执行、绝不会把源码/密钥当静态文本泄露）；
'   * conn.asp 模板由本页按已知格式整体再生，不拼接旧文件内容。
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim adminCur, act, msg, msgCls
Dim connText, cfgSrv, cfgPort, cfgDb, cfgUid, snSaved
Dim srv, port, dbname, uid, pwd, cs, newContent, errDesc
adminCur = "site"
msg = ""
msgCls = "is-success"
snSaved = ""

' ================= 文件工具（UTF-8 无 BOM） =================

Function ReadUtf8File(ByVal path)
    Dim st, t
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 1
    st.Open
    st.LoadFromFile path
    st.Position = 0
    st.Type = 2
    st.Charset = "utf-8"
    t = st.ReadText
    st.Close
    Set st = Nothing
    If Left(t, 1) = ChrW(65279) Then t = Mid(t, 2)   ' 去除可能残留的 BOM 字符
    ReadUtf8File = t
End Function

' 写 UTF-8 无 BOM（安全版）：AxonASP 环境下曾出现 Stream 直接覆盖
' 目标文件导致其被置空的问题，故改为四步走——
'   1) 内存生成无 BOM UTF-8 字节；2) 落盘到临时文件（.tmp.asp 后缀，
'      被请求时按脚本执行、不泄露内容）；3) 读回验证与原文一致；
'   4) 用 FSO 覆盖替换目标文件并清理临时文件。
' 任何一步抛错或验证不过，立即返回 False，目标文件全程未被触碰。
Function SaveUtf8File(ByVal path, ByVal text)
    Dim st, head, bin, b2, tmp, back, fso
    SaveUtf8File = False
    tmp = path & ".tmp.asp"
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.WriteText text
    st.Position = 0
    st.Type = 1
    head = st.Read(3)
    If head(0) = 239 And head(1) = 187 And head(2) = 191 Then
        bin = st.Read(st.Size - 3)   ' 跳过 BOM 后的全部字节
    Else
        st.Position = 0
        bin = st.Read(st.Size)
    End If
    st.Close
    Set st = Nothing
    If LenB(bin) = 0 Then Exit Function
    Set b2 = Server.CreateObject("ADODB.Stream")
    b2.Type = 1
    b2.Open
    b2.Write bin
    b2.SaveToFile tmp, 2      ' adSaveCreateOverWrite（只针对临时文件）
    b2.Close
    Set b2 = Nothing
    back = ReadUtf8File(tmp)  ' 读回验证：内容与原文一致才允许替换
    If back <> text Then Exit Function
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile tmp, path, True
    fso.DeleteFile tmp, True
    Set fso = Nothing
    SaveUtf8File = True
End Function

' 备份为 原名.bak.asp（.asp 后缀：被请求时只会当作脚本执行，不泄露源码）
Sub BackupFile(ByVal path)
    Dim fso
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile path, path & ".bak.asp", True
    Set fso = Nothing
End Sub

' 写入值安全校验：出现任一危险序列即拒绝
' （ASP 定界符以拼接构造，避免源码中出现会提前闭合脚本块的字符序列）
Function HasBadSeq(ByVal s)
    HasBadSeq = (InStr(s, "<%") > 0 Or InStr(s, "%" & ">") > 0 Or InStr(s, """") > 0 _
        Or InStr(s, vbCr) > 0 Or InStr(s, vbLf) > 0)
End Function

' 从 conn.asp 文本中解析连接串单项配置（如 Server=127.0.0.1;）
' 纯字符串定位实现（不依赖 RegExp 对象，降低引擎组件耦合）
Function CfgVal(ByVal content, ByVal key)
    Dim p, e, v
    CfgVal = ""
    p = InStr(1, content, key & "=", 1)   ' 1 = vbTextCompare，键名大小写不敏感
    If p = 0 Then Exit Function
    p = p + Len(key) + 1
    e = InStr(p, content, ";")
    If e = 0 Then e = Len(content) + 1
    v = Mid(content, p, e - p)
    v = Replace(v, """", "")              ' 容错：去除可能包裹的引号
    CfgVal = Trim(v)
End Function

' 用候选连接串真实打开一次连接（ConnectionTimeout 8 秒，快速失败）
Function TestConn(ByVal cs, ByRef errDesc)
    Dim t
    errDesc = ""
    TestConn = False
    On Error Resume Next
    Set t = Server.CreateObject("ADODB.Connection")
    t.ConnectionTimeout = 8
    t.Open cs
    If Err.Number <> 0 Then
        errDesc = Err.Description & "（0x" & Hex(Err.Number) & "）"
    Else
        t.Close
        TestConn = True
    End If
    Set t = Nothing
    On Error GoTo 0
End Function

' ================= 读取当前配置（表单回显用） =================
connText = ReadUtf8File(Server.MapPath("conn.asp"))
cfgSrv = CfgVal(connText, "Server")
cfgPort = CfgVal(connText, "Port")
cfgDb = CfgVal(connText, "Database")
cfgUid = CfgVal(connText, "Uid")

' ================= 板块一：站点名称 =================
act = Request.QueryString("act") & ""
If act = "sitename" Then
    snSaved = Trim(Request.Form("sitename") & "")
    If snSaved = "" Then
        msg = "站点名称不能为空"
        msgCls = "is-danger"
    ElseIf Len(snSaved) > 30 Then
        msg = "站点名称不能超过 30 字"
        msgCls = "is-danger"
    ElseIf HasBadSeq(snSaved) Then
        msg = "站点名称不能包含双引号、换行或 ASP 定界符"
        msgCls = "is-danger"
    Else
        newContent = "<%" & vbCrLf & _
            "' siteinfo.asp — 站点信息常量（UTF-8 无 BOM）" & vbCrLf & _
            "' 由 管理中心 → 站点信息（admin_site.asp）自动生成改写；" & vbCrLf & _
            "' 手工修改本文件同样立即生效。改写前自动备份为 siteinfo.bak.asp。" & vbCrLf & _
            "' SITE_NAME 用于：顶部导航品牌名（nav.asp）、登录页标题（login.asp）。" & vbCrLf & _
            "Const SITE_NAME = """ & snSaved & """" & vbCrLf & "%" & ">" & vbCrLf
        On Error Resume Next
        BackupFile Server.MapPath("siteinfo.asp")
        If Err.Number <> 0 Then
            msg = "备份原文件失败：" & Err.Description
            msgCls = "is-danger"
        Else
            Err.Clear
            If Not SaveUtf8File(Server.MapPath("siteinfo.asp"), newContent) Then
                msg = "写入失败（站点名称未修改，原文件未改动，可重试）"
                msgCls = "is-danger"
                If Err.Number <> 0 Then msg = msg & "：" & Err.Description
            Else
                msg = "站点名称已更新：" & snSaved
            End If
        End If
        On Error GoTo 0
    End If
End If

' ================= 板块二：数据库连接信息 =================
If act = "dbconn" Then
    srv = Trim(Request.Form("srv") & "")
    port = Trim(Request.Form("port") & "")
    dbname = Trim(Request.Form("dbname") & "")
    uid = Trim(Request.Form("uid") & "")
    pwd = Request.Form("pwd") & ""
    If port = "" Then
        port = "3306"
    ElseIf Not IsNumeric(port) Then
        port = ""
    End If
    If srv = "" Or dbname = "" Or uid = "" Then
        msg = "服务器、数据库与用户名不能为空"
        msgCls = "is-danger"
    ElseIf port = "" Then
        msg = "端口必须为数字"
        msgCls = "is-danger"
    ElseIf HasBadSeq(srv) Or HasBadSeq(port) Or HasBadSeq(dbname) Or HasBadSeq(uid) Or HasBadSeq(pwd) _
        Or InStr(srv & port & dbname & uid & pwd, ";") > 0 Then
        msg = "连接信息不能包含分号、双引号、换行或 ASP 定界符"
        msgCls = "is-danger"
    Else
        If pwd = "" Then pwd = CfgVal(connText, "Pwd")   ' 留空沿用现有密码
        cs = "Driver=MySQL;Server=" & srv & ";Port=" & port & ";Database=" & dbname & ";Uid=" & uid & ";Pwd=" & pwd & ";"
        If TestConn(cs, errDesc) Then
            newContent = "<%" & vbCrLf & _
                "Option Explicit" & vbCrLf & _
                "' 连接参数说明：Driver=MySQL 为 Windows ODBC 驱动写法；若站点迁移到" & vbCrLf & _
                "' Linux（AxonASP），请按其文档调整此行驱动前缀（其余参数不变），仅改本文件即可。" & vbCrLf & _
                "' connReady 标志：连接失败时页面可据此跳转 install.asp 引导安装（而非 500 报错）。" & vbCrLf & _
                "Dim conn, connReady" & vbCrLf & _
                "connReady = False" & vbCrLf & _
                "On Error Resume Next" & vbCrLf & _
                "Set conn = Server.CreateObject(""ADODB.Connection"")" & vbCrLf & _
                "conn.ConnectionString =  ""Driver=MySQL;Server=" & srv & ";Port=" & port & _
                ";Database=" & dbname & ";Uid=" & uid & ";Pwd=" & pwd & ";""" & vbCrLf & _
                "conn.Open" & vbCrLf & _
                "If Err.Number = 0 Then connReady = True" & vbCrLf & _
                "Err.Clear" & vbCrLf & _
                "On Error GoTo 0" & vbCrLf & "%" & ">" & vbCrLf
            On Error Resume Next
            BackupFile Server.MapPath("conn.asp")
            If Err.Number <> 0 Then
                msg = "备份原 conn.asp 失败：" & Err.Description
                msgCls = "is-danger"
            Else
                Err.Clear
                If Not SaveUtf8File(Server.MapPath("conn.asp"), newContent) Then
                    msg = "写入 conn.asp 失败（原文件未改动，可从 conn.asp.bak.asp 恢复，可重试）"
                    msgCls = "is-danger"
                    If Err.Number <> 0 Then msg = msg & "：" & Err.Description
                Else
                    msg = "数据库连接信息已更新，连接测试通过。原文件已备份为 conn.asp.bak.asp。"
                    cfgSrv = srv : cfgPort = port : cfgDb = dbname : cfgUid = uid
                End If
            End If
            On Error GoTo 0
        Else
            msg = "连接测试失败，原连接信息未做任何改动：" & errDesc
            msgCls = "is-danger"
        End If
    End If
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>管理中心 - 站点信息</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心 · 站点信息</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
        <%If msg <> "" Then%>
        <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
        <%End If%>

        <div class="box">
          <h2 class="title is-5">站点名称</h2>
          <p class="help mb-2">显示于顶部导航品牌区与登录页标题。改写 siteinfo.asp（改写前自动备份为 siteinfo.bak.asp）。</p>
          <form method="post" action="admin_site.asp?act=sitename" onsubmit="showPageLoading('正在保存…');">
            <div class="field is-grouped is-align-items-center">
              <div class="control is-expanded">
                <input class="input" type="text" name="sitename" maxlength="30" value="<%=Server.HTMLEncode(SITE_NAME)%>" required>
              </div>
              <div class="control"><button class="button is-link" type="submit">保存</button></div>
            </div>
          </form>
        </div>

        <div class="box">
          <h2 class="title is-5">数据库连接信息</h2>
          <p class="help mb-2">
            当前连接：Server <%=Server.HTMLEncode(cfgSrv)%> · Port <%=Server.HTMLEncode(cfgPort)%> ·
            Database <%=Server.HTMLEncode(cfgDb)%> · Uid <%=Server.HTMLEncode(cfgUid)%> · 密码已配置（不回显）。
            保存前会用新连接信息做一次真实连接测试，测试不通过则不改动任何文件；
            改写 conn.asp 前自动备份为 conn.asp.bak.asp（异常时可用其恢复）。
          </p>
          <form method="post" action="admin_site.asp?act=dbconn" onsubmit="showPageLoading('正在测试并保存连接信息…');">
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="srv">服务器</label></div>
              <div class="ufield-body"><input class="input" type="text" id="srv" name="srv" value="<%=Server.HTMLEncode(cfgSrv)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="port">端口</label></div>
              <div class="ufield-body"><input class="input" type="text" id="port" name="port" value="<%=Server.HTMLEncode(cfgPort)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="dbname">数据库</label></div>
              <div class="ufield-body"><input class="input" type="text" id="dbname" name="dbname" value="<%=Server.HTMLEncode(cfgDb)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="uid">用户名</label></div>
              <div class="ufield-body"><input class="input" type="text" id="uid" name="uid" value="<%=Server.HTMLEncode(cfgUid)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="pwd">密码</label></div>
              <div class="ufield-body"><input class="input" type="password" id="pwd" name="pwd" autocomplete="new-password" placeholder="留空则沿用现有密码"></div>
            </div>
            <div class="ufield-actions">
              <button class="button is-link" type="submit"><span class="icon is-small"><i data-lucide="database"></i></span><span>测试并保存</span></button>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
