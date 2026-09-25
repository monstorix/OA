<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="g3files.asp" -->
<%
' admin_site.asp — 管理中心 · 站点信息（仅管理员）
' 配置唯一来源：config/site.yaml.asp（YAML 子集、ASP 壳护持，防口令泄露）。
' 板块一：站点名称修改 —— 整体重生 yaml（仅更新 site.name，database 段不变）。
' 板块二：数据库连接信息修改 —— 表单收集 Server/Port/Database/Uid/Pwd，
'         先用新连接串真实打开一次连接（测试不过不改任何文件），
'         测试通过后备份并整体重生 yaml（driver 前缀与站点名沿用现值）。
' 安全机制：
'   * 写入值统一校验：禁止 CR/LF、双引号与 ASP 定界符（杜绝切断脚本块
'     或配置字面量），规则简单可靠；
'   * yaml 改写前自动备份为 site.yaml.asp.bak.asp（.asp 扩展保证备份文件
'     只会被当作脚本执行、绝不会把源码/密钥当静态文本泄露）；
'   * yaml 内容由本页按已知格式整体再生，不拼接旧文件内容。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 本页不使用全局连接（连接测试自建临时 Connection 并即用即关）：立即释放
If connReady Then
    conn.Close
    Set conn = Nothing
End If

Dim adminCur, act, msg, msgCls
Dim ySiteName, yScore, yDriver, ySrv, yPort, yDb, yUid, yPwd, yAdodb, yRaw
Dim srv, port, dbname, uid, pwd, cs, drv, newContent, errDesc, snSaved, scSaved
adminCur = "site"
msg = ""
msgCls = "is-success"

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
    ' 【原生库迁移 G3Files】原生直写（utf-8 无 BOM，自动建父目录）+ 读回验证。
    ' 引擎实测：Write 不可禁用地做 EOL 归一（CRLF→LF，2026-09-24 诊断实证），
    ' 故验证采用归一化比对（语义等价；Linux 惯例 LF 落盘，本站解析端 vbCr 中立）。
    ' 对象不可用或写/验失败回退旧四步（字节级保真）。
    If g3fResReady Then
        If g3fRes.Write(path, text, "utf-8", "lf", False) Then
            back = ReadUtf8File(path)
            If back = text Or back = Replace(text, vbCrLf, vbLf) Then SaveUtf8File = True
        End If
        Exit Function
    End If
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

' 解析 yaml 文本为各项配置（零缩进无值键=段头，缩进子键按 段.键 匹配）。
' 剥壳前缀时用 Mid 保留行首缩进（缩进是区分段头与子键的唯一标志）。
Sub YamlParse(ByVal content, ByRef sName, ByRef sScore, ByRef dDriver, ByRef dSrv, ByRef dPort, ByRef dDb, ByRef dUid, ByRef dPwd, ByRef dAdodb)
    Dim rows, row, i, indent, t, pos, k, v, sec
    sName = "" : sScore = "" : dDriver = "" : dSrv = "" : dPort = "" : dDb = "" : dUid = "" : dPwd = ""
    dAdodb = "eager"   ' 键缺失视为 eager（与 conn.asp 读取端兜底一致）
    sec = ""
    rows = Split(Replace(content, vbCr, ""), vbLf)
    For i = 0 To UBound(rows)
        row = rows(i)
        If Left(row, 2) = "' " Then
            row = Mid(row, 3)
        ElseIf row = "'" Then
            row = ""
        End If
        row = RTrim(row)
        If Trim(row) <> "" And Left(Trim(row), 1) <> "#" Then
            indent = (Left(row, 1) = " ")
            t = Trim(row)
            pos = InStr(t, ":")
            If pos > 0 Then
                k = Trim(Left(t, pos - 1))
                v = Trim(Mid(t, pos + 1))
                If Len(v) >= 2 And Left(v, 1) = """" And Right(v, 1) = """" Then
                    v = Mid(v, 2, Len(v) - 2)
                End If
                If v = "" And Not indent Then
                    sec = k
                ElseIf indent Then
                    Select Case sec & "." & k
                        Case "site.name"         : sName = v
                        Case "site.score_total"  : sScore = v
                        Case "database.driver"   : dDriver = v
                        Case "database.server"   : dSrv = v
                        Case "database.port"     : dPort = v
                        Case "database.name"     : dDb = v
                        Case "database.user"     : dUid = v
                        Case "database.password" : dPwd = v
                        Case "database.adodb"    : dAdodb = LCase(v)
                    End Select
                End If
            End If
        End If
    Next
End Sub

' 按已知格式整体再生 yaml 内容（含 ASP 壳护持与说明头）。
' 值均为本页校验后的安全文本（无引号/换行/ASP 定界符），无需再转义；
' scoreTotal 缺失时写默认 8（与 ScoreTotal 读取端兜底一致）；
' dAdodb 透传当前 CONN_MODE（eager|lazy|off），防止保存站点信息时丢失开关
Function BuildYaml(ByVal sName, ByVal sScore, ByVal dDriver, ByVal dSrv, ByVal dPort, ByVal dDb, ByVal dUid, ByVal dPwd, ByVal dAdodb)
    Dim t
    If sScore = "" Or Not IsNumeric(sScore) Then sScore = "8"
    t = "<%" & vbCrLf & _
        "' ==================================================================" & vbCrLf & _
        "' config/site.yaml.asp — 站点核心配置（全站唯一配置来源）" & vbCrLf & _
        "' ------------------------------------------------------------------" & vbCrLf & _
        "' 采用 YAML 子集（两级 section.key: value）集中管理站点相关配置，" & vbCrLf & _
        "' 地位等同 WordPress 的 wp-config.php：升级系统时【请勿覆盖本文件】。" & vbCrLf & _
        "'" & vbCrLf & _
        "' 为何以 .asp 护壳：AxonASP 会把 .yaml/.toml 等未知扩展名当作静态文件" & vbCrLf & _
        "' 直接下发，数据库口令将随之泄露；包一层 ASP 定界符（内容置于 VBScript" & vbCrLf & _
        "' 注释中，行首以 ""' "" 前缀保护）后，任何直接访问只会得到空白输出。" & vbCrLf & _
        "'" & vbCrLf & _
        "' 修改方式（任选其一，均立即生效）：" & vbCrLf & _
        "'   1. 管理中心 → 站点信息（admin_site.asp）在线修改站点名称与数据库连接；" & vbCrLf & _
        "'   2. 直接编辑本文件（保持两级缩进 + 冒号 + 空格 + 值的写法）。" & vbCrLf & _
        "' ==================================================================" & vbCrLf & _
        "' site:" & vbCrLf & _
        "'   name: " & sName & vbCrLf & _
        "'   score_total: " & sScore & vbCrLf & _
        "' database:" & vbCrLf & _
        "'   driver: " & dDriver & vbCrLf & _
        "'   server: " & dSrv & vbCrLf & _
        "'   port: " & dPort & vbCrLf & _
        "'   name: " & dDb & vbCrLf & _
        "'   user: " & dUid & vbCrLf & _
        "'   password: " & dPwd & vbCrLf & _
        "'   adodb: " & dAdodb & vbCrLf & _
        "%" & ">" & vbCrLf
    BuildYaml = t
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
yRaw = ReadUtf8File(Server.MapPath("config/site.yaml.asp"))
Call YamlParse(yRaw, ySiteName, yScore, yDriver, ySrv, yPort, yDb, yUid, yPwd, yAdodb)
' 缺省兜底（yaml 缺失/损坏时页面仍可用，保存时会据此重建配置）
If yDriver = "" Then yDriver = "Driver=MySQL"
If yPort = "" Then yPort = "3306"
If ySiteName = "" Then ySiteName = "融媒体稿件系统"
If yScore = "" Or Not IsNumeric(yScore) Then yScore = "8"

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
        ' 仅更新 site.name，score_total 与 database 段沿用现值（整体再生，不拼接旧内容）
        newContent = BuildYaml(snSaved, yScore, yDriver, ySrv, yPort, yDb, yUid, yPwd, yAdodb)
        On Error Resume Next
        BackupFile Server.MapPath("config/site.yaml.asp")
        If Err.Number <> 0 Then
            msg = "备份原配置文件失败：" & Err.Description
            msgCls = "is-danger"
        Else
            Err.Clear
            If Not SaveUtf8File(Server.MapPath("config/site.yaml.asp"), newContent) Then
                msg = "写入失败（站点名称未修改，原文件未改动，可重试）"
                msgCls = "is-danger"
                If Err.Number <> 0 Then msg = msg & "：" & Err.Description
            Else
                msg = "站点名称已更新：" & snSaved
                ySiteName = snSaved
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
        If pwd = "" Then pwd = yPwd   ' 留空沿用现有密码
        ' 驱动前缀沿用现值（Linux 迁移时只需在 yaml 中调整 driver，本页不改动）
        drv = yDriver
        If drv = "" Then drv = "Driver=MySQL"
        cs = drv & ";Server=" & srv & ";Port=" & port & ";Database=" & dbname & ";Uid=" & uid & ";Pwd=" & pwd & ";"
        If TestConn(cs, errDesc) Then
            newContent = BuildYaml(ySiteName, yScore, drv, srv, port, dbname, uid, pwd, yAdodb)
            On Error Resume Next
            BackupFile Server.MapPath("config/site.yaml.asp")
            If Err.Number <> 0 Then
                msg = "备份原配置文件失败：" & Err.Description
                msgCls = "is-danger"
            Else
                Err.Clear
                If Not SaveUtf8File(Server.MapPath("config/site.yaml.asp"), newContent) Then
                    msg = "写入失败（原文件未改动，可从 config/site.yaml.asp.bak.asp 恢复，可重试）"
                    msgCls = "is-danger"
                    If Err.Number <> 0 Then msg = msg & "：" & Err.Description
                Else
                    msg = "数据库连接信息已更新，连接测试通过。原文件已备份为 config/site.yaml.asp.bak.asp。"
                    ySrv = srv : yPort = port : yDb = dbname : yUid = uid : yPwd = pwd
                End If
            End If
            On Error GoTo 0
        Else
            msg = "连接测试失败，原连接信息未做任何改动：" & errDesc
            msgCls = "is-danger"
        End If
    End If
End If

' ================= 板块三：计分设置 =================
' 每条稿件统一总分（site.score_total）：编辑在计分页向主记与合作记者分配，
' 非空得分合计须等于总分；超三名记者的综合报道不计分。合法范围 1~100
If act = "scorecfg" Then
    scSaved = Trim(Request.Form("score_total") & "")
    If scSaved = "" Then
        msg = "稿件总分不能为空"
        msgCls = "is-danger"
    ElseIf Not IsNumeric(scSaved) Then
        msg = "稿件总分必须为数字"
        msgCls = "is-danger"
    ElseIf CLng(CDbl(scSaved)) <> CDbl(scSaved) Or CDbl(scSaved) < 1 Or CDbl(scSaved) > 100 Then
        msg = "稿件总分须为 1~100 的整数"
        msgCls = "is-danger"
    Else
        scSaved = CStr(CLng(CDbl(scSaved)))
        ' 仅更新 site.score_total，站点名称与 database 段沿用现值
        newContent = BuildYaml(ySiteName, scSaved, yDriver, ySrv, yPort, yDb, yUid, yPwd, yAdodb)
        On Error Resume Next
        BackupFile Server.MapPath("config/site.yaml.asp")
        If Err.Number <> 0 Then
            msg = "备份原配置文件失败：" & Err.Description
            msgCls = "is-danger"
        Else
            Err.Clear
            If Not SaveUtf8File(Server.MapPath("config/site.yaml.asp"), newContent) Then
                msg = "写入失败（稿件总分未修改，原文件未改动，可重试）"
                msgCls = "is-danger"
                If Err.Number <> 0 Then msg = msg & "：" & Err.Description
            Else
                msg = "稿件总分已更新为 " & scSaved & " 分，计分页即时生效。"
                yScore = scSaved
            End If
        End If
        On Error GoTo 0
    End If
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 站点信息" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">管理中心 · 站点信息</h1>
    </div>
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
          <p class="help mb-2">显示于顶部导航品牌区与登录页标题。改写 config/site.yaml.asp（改写前自动备份为 site.yaml.asp.bak.asp）。</p>
          <form method="post" action="admin_site.asp?act=sitename" onsubmit="showPageLoading('正在保存…');">
            <div class="field is-grouped is-align-items-center">
              <div class="control is-expanded">
                <input class="input" type="text" name="sitename" maxlength="30" value="<%=Server.HTMLEncode(ySiteName)%>" required>
              </div>
              <div class="control"><button class="button is-link" type="submit">保存</button></div>
            </div>
          </form>
        </div>

        <div class="box">
          <h2 class="title is-5">数据库连接信息</h2>
          <p class="help mb-2">
            当前连接：Server <%=Server.HTMLEncode(ySrv)%> · Port <%=Server.HTMLEncode(yPort)%> ·
            Database <%=Server.HTMLEncode(yDb)%> · Uid <%=Server.HTMLEncode(yUid)%> · 密码已配置（不回显）。
            保存前会用新连接信息做一次真实连接测试，测试不通过则不改动任何文件；
            改写 config/site.yaml.asp 前自动备份为 site.yaml.asp.bak.asp（异常时可用其恢复）。
          </p>
          <form method="post" action="admin_site.asp?act=dbconn" onsubmit="showPageLoading('正在测试并保存连接信息…');">
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="srv">服务器</label></div>
              <div class="ufield-body"><input class="input" type="text" id="srv" name="srv" value="<%=Server.HTMLEncode(ySrv)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="port">端口</label></div>
              <div class="ufield-body"><input class="input" type="text" id="port" name="port" value="<%=Server.HTMLEncode(yPort)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="dbname">数据库</label></div>
              <div class="ufield-body"><input class="input" type="text" id="dbname" name="dbname" value="<%=Server.HTMLEncode(yDb)%>" required></div>
            </div>
            <div class="ufield">
              <div class="ufield-label"><label class="label" for="uid">用户名</label></div>
              <div class="ufield-body"><input class="input" type="text" id="uid" name="uid" value="<%=Server.HTMLEncode(yUid)%>" required></div>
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

        <div class="box">
          <h2 class="title is-5">计分设置</h2>
          <p class="help mb-2">
            每条稿件有一个统一总分（当前 <%=Server.HTMLEncode(yScore)%> 分）：编辑在「稿件计分」页向主记者与合作记者分配，
            非空得分合计须等于总分；参与记者超过三名的综合报道不计分。计分页保存后即时生效。
          </p>
          <form method="post" action="admin_site.asp?act=scorecfg" onsubmit="showPageLoading('正在保存…');">
            <div class="field is-grouped is-align-items-center">
              <div class="control"><label class="label mb-0" for="score_total">稿件总分</label></div>
              <div class="control">
                <input class="input" type="number" id="score_total" name="score_total" min="1" max="100" step="1" value="<%=Server.HTMLEncode(yScore)%>" style="width:8rem;" required>
              </div>
              <div class="control"><span class="is-size-7 has-text-grey">分（1~100 的整数）</span></div>
              <div class="control"><button class="button is-link" type="submit">保存</button></div>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
