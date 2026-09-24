<% @language="vbscript" %>
<!--#include file="md5.inc" -->
<!--#include file="g3files.asp" -->
<%
' install.asp — 站点安装向导（单页 · WordPress 式 5 分钟安装）
' 自足运行：不 include conn.asp/siteinfo.asp（二者可能尚不存在或无效），
' 全部工具函数（SQL 转义、UTF-8 读写、备份、安全替换）内置于本页。
'
' 流程：
'   1. 已安装判定（install.lock 存在，或现有配置可连库且 oauser 有数据）→ 拒绝重装
'   2. 环境自检（组件可用性 + 目录写权限）→ 安装表单（数据库 / 站点名称 / 管理员账号）
'   3. 提交后依序执行：连接并按需建库 → 建表（6 张，含 DocPlain 生成列与
'      doc_reporters 计分绑定表）→ 创建管理员 → 安全写入 config/site.yaml.asp →
'      校验 conn.asp / siteinfo.asp 解析模板版本 → 写 install.lock
'   4. 完成页：登录入口 + 新站引导清单 + 安全提示（删除 install.asp）
' 配置架构（WordPress 式）：站点名称与数据库连接统一存于 config/site.yaml.asp
' （ASP 壳护持防口令泄露）；conn.asp / siteinfo.asp 为固定解析模板（代码），
' 升级时可随发行包整文件替换而配置不受影响。
' 跨平台约束（Linux 迁移目标）：仅使用 ADODB.Connection/Stream 与
' Scripting.FileSystemObject（AxonASP 引擎层实现）；MD5 为纯 VBScript（md5.inc）。
Option Explicit

' pageTitle：pagehead.asp（公共头）引用的页面标题（本页 Option Explicit 需声明）
Dim pageTitle

' ================= 全局状态 =================
Dim lockPath, installed, installTime
lockPath = Server.MapPath("install.lock")
installed = FsoFileExists(lockPath)

' ================= 工具函数（自足） =================

Function FsoFileExists(ByVal p)
    Dim f
    FsoFileExists = False
    On Error Resume Next
    Set f = Server.CreateObject("Scripting.FileSystemObject")
    If f.FileExists(p) Then FsoFileExists = True
    Set f = Nothing
    On Error GoTo 0
End Function

Function FsoFileLen(ByVal p)
    Dim f
    FsoFileLen = -1
    On Error Resume Next
    Set f = Server.CreateObject("Scripting.FileSystemObject")
    If f.FileExists(p) Then FsoFileLen = f.GetFile(p).Size
    Set f = Nothing
    On Error GoTo 0
End Function

Function ReadUtf8File(ByVal path)
    Dim st, t
    ReadUtf8File = ""
    ' 【原生库迁移 G3Files】原生 Read 优先（BOM 自动识别），不可用回退 Stream
    If g3fResReady Then
        On Error Resume Next
        Err.Clear
        ReadUtf8File = g3fRes.Read(path, "utf-8")
        If Err.Number <> 0 Then
            Err.Clear
            ReadUtf8File = ""
        End If
        On Error GoTo 0
        If ReadUtf8File <> "" Then
            If Left(ReadUtf8File, 1) = ChrW(65279) Then ReadUtf8File = Mid(ReadUtf8File, 2)
            Exit Function
        End If
    End If
    On Error Resume Next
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
    If Err.Number <> 0 Then
        Err.Clear
        ReadUtf8File = ""
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0
    If Left(t, 1) = ChrW(65279) Then t = Mid(t, 2)
    ReadUtf8File = t
End Function

' 写 UTF-8 无 BOM（安全版）：临时文件 → 读回验证 → FSO 替换，失败不触碰原文件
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
    On Error Resume Next
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.WriteText text
    st.Position = 0
    st.Type = 1
    head = st.Read(3)
    If head(0) = 239 And head(1) = 187 And head(2) = 191 Then
        bin = st.Read(st.Size - 3)
    Else
        st.Position = 0
        bin = st.Read(st.Size)
    End If
    st.Close
    Set st = Nothing
    If Err.Number <> 0 Or LenB(bin) = 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    Set b2 = Server.CreateObject("ADODB.Stream")
    b2.Type = 1
    b2.Open
    b2.Write bin
    b2.SaveToFile tmp, 2
    b2.Close
    Set b2 = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    back = ReadUtf8File(tmp)
    If back <> text Then
        On Error GoTo 0
        Exit Function
    End If
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile tmp, path, True
    fso.DeleteFile tmp, True
    Set fso = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0
    SaveUtf8File = True
End Function

' 备份为 原名.bak.asp（原文件不存在时静默跳过）
Sub BackupIfExists(ByVal path)
    Dim fso
    If Not FsoFileExists(path) Then Exit Sub
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile path, path & ".bak.asp", True
    Set fso = Nothing
End Sub

' SQL 字符串字面量转义（与全站 SqlStr 口径一致：\ 与 ' 均加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

' 写入值安全校验：禁止双引号、换行与 ASP 定界符（定界符以拼接构造避免提前闭合脚本块）
Function HasBadSeq(ByVal s)
    HasBadSeq = (InStr(s, "<%") > 0 Or InStr(s, "%" & ">") > 0 Or InStr(s, """") > 0 _
        Or InStr(s, vbCr) > 0 Or InStr(s, vbLf) > 0)
End Function

' 从 conn.asp 文本解析连接串单项（纯字符串定位，键名大小写不敏感）
Function CfgVal(ByVal content, ByVal key)
    Dim p, e, v
    CfgVal = ""
    p = InStr(1, content, key & "=", 1)
    If p = 0 Then Exit Function
    p = p + Len(key) + 1
    e = InStr(p, content, ";")
    If e = 0 Then e = Len(content) + 1
    v = Mid(content, p, e - p)
    v = Replace(v, """", "")
    CfgVal = Trim(v)
End Function

' 用候选连接串真实打开一次连接（8 秒快速失败）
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

' 生成 config/site.yaml.asp 文本（ASP 壳护持 + 说明头，格式与发行版一致；
' 值均经本页 HasBadSeq 校验，无引号/换行/定界符，无需再转义）。
' adodb 键固定输出 eager：全新安装无既有模式可透传；对已运行 off 模式的站点
' 重新执行安装向导会整体重写配置（本就重置数据库连接），模式一并复位 eager
Function BuildYamlFile(ByVal sName, ByVal dSrv, ByVal dPort, ByVal dDb, ByVal dUid, ByVal dPwd)
    Dim t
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
        "'   score_total: 8" & vbCrLf & _
        "' database:" & vbCrLf & _
        "'   driver: Driver=MySQL" & vbCrLf & _
        "'   server: " & dSrv & vbCrLf & _
        "'   port: " & dPort & vbCrLf & _
        "'   name: " & dDb & vbCrLf & _
        "'   user: " & dUid & vbCrLf & _
        "'   password: " & dPwd & vbCrLf & _
        "'   adodb: eager" & vbCrLf & _
        "%" & ">" & vbCrLf
    BuildYamlFile = t
End Function

' 确保 config 子目录存在（不存在时创建）
Sub EnsureConfigDir()
    Dim fso, d
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    d = Server.MapPath("config")
    If Not fso.FolderExists(d) Then fso.CreateFolder d
    Set fso = Nothing
End Sub

' 组件自检：能创建返回 True
Function CompOk(ByVal progId)
    Dim o
    CompOk = False
    On Error Resume Next
    Set o = Server.CreateObject(progId)
    If Err.Number = 0 Then CompOk = True
    Set o = Nothing
    Err.Clear
    On Error GoTo 0
End Function

' 目录写权限探针：写入并删除一个临时文件
Function DirWritable()
    Dim fso, probe
    DirWritable = False
    probe = Server.MapPath("install_probe.tmp")
    On Error Resume Next
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    Dim fh
    Set fh = fso.CreateTextFile(probe, True)
    fh.Write "probe"
    fh.Close
    If Err.Number = 0 Then
        fso.DeleteFile probe, True
        DirWritable = True
    Else
        Err.Clear
    End If
    Set fso = Nothing
    On Error GoTo 0
End Function

' 已安装深度判定：现有配置能连库且 oauser 表有数据
' （install.lock 缺失时的兜底防线，防止已部署站点被任何人重装覆盖）
' 配置来源优先 config/site.yaml.asp（新架构）；解析不到连接参数时回退
' 旧版 conn.asp 字面量解析（兼容升级前的旧部署）。
Function DetectInstalledByConn()
    Dim txt, cs, srv, port, dbn, uid, pwd, drv, cn, rs, cnt
    Dim rows, row, i, t, pos, k, v, indent, sec
    DetectInstalledByConn = False
    srv = "" : port = "" : dbn = "" : uid = "" : pwd = "" : drv = ""
    ' ---- 优先：解析 config/site.yaml.asp（与全站解析器同口径） ----
    txt = ReadUtf8File(Server.MapPath("config/site.yaml.asp"))
    If txt <> "" Then
        sec = ""
        rows = Split(Replace(txt, vbCr, ""), vbLf)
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
                            Case "database.driver"   : drv = v
                            Case "database.server"   : srv = v
                            Case "database.port"     : port = v
                            Case "database.name"     : dbn = v
                            Case "database.user"     : uid = v
                            Case "database.password" : pwd = v
                        End Select
                    End If
                End If
            End If
        Next
    End If
    ' ---- 回退：旧版 conn.asp 字面量连接串（升级前的旧部署） ----
    If srv = "" Or dbn = "" Or uid = "" Then
        txt = ReadUtf8File(Server.MapPath("conn.asp"))
        srv = CfgVal(txt, "Server")
        port = CfgVal(txt, "Port")
        dbn = CfgVal(txt, "Database")
        uid = CfgVal(txt, "Uid")
        pwd = CfgVal(txt, "Pwd")
    End If
    If srv = "" Or dbn = "" Or uid = "" Then Exit Function
    If port = "" Then port = "3306"
    If drv = "" Then drv = "Driver=MySQL"
    cs = drv & ";Server=" & srv & ";Port=" & port & ";Database=" & dbn & ";Uid=" & uid & ";Pwd=" & pwd & ";"
    If Not TestConn(cs, "") Then Exit Function
    On Error Resume Next
    Set cn = Server.CreateObject("ADODB.Connection")
    cn.Open cs
    Set rs = cn.Execute("SELECT COUNT(*) AS cnt FROM oauser")
    If Err.Number = 0 Then
        cnt = CLng(rs("cnt") & "")
        rs.Close
        If cnt > 0 Then DetectInstalledByConn = True
    Else
        Err.Clear
    End If
    cn.Close
    Set cn = Nothing
    On Error GoTo 0
End Function

' ================= 已安装判定 =================
If Not installed Then
    If DetectInstalledByConn() Then
        installed = True
    End If
End If

' ================= 安装执行 =================
Dim act, stepLog, stepErr, done
Dim dbServer, dbPort, dbName, dbUid, dbPwd
Dim siteName, adminName, adminPass, adminPass2, connStr
Dim okConn, okTables, okAdmin, okCfgFile, okTplCheck, okLock
Dim cn2, rs2, verTxt

act = Request.QueryString("act") & ""
done = False
stepLog = ""
stepErr = ""

If act = "run" And Not installed Then
    dbServer = Trim(Request.Form("db_server") & "")
    dbPort = Trim(Request.Form("db_port") & "")
    dbName = Trim(Request.Form("db_name") & "")
    dbUid = Trim(Request.Form("db_uid") & "")
    dbPwd = Request.Form("db_pwd") & ""
    siteName = Trim(Request.Form("site_name") & "")
    adminName = Trim(Request.Form("admin_name") & "")
    adminPass = Request.Form("admin_pass") & ""
    adminPass2 = Request.Form("admin_pass2") & ""

    ' ---------- 输入校验 ----------
    If dbServer = "" Or dbName = "" Or dbUid = "" Then
        stepErr = "数据库服务器、数据库名与用户名不能为空"
    ElseIf Not IsNumeric(dbPort) Then
        stepErr = "端口必须为数字"
    ElseIf HasBadSeq(dbServer & dbPort & dbUid & dbPwd) Or InStr(dbServer & dbPort & dbUid & dbPwd, ";") > 0 Then
        stepErr = "数据库连接信息不能包含分号、双引号、换行或 ASP 定界符"
    ElseIf Not DbNameOk(dbName) Then
        stepErr = "数据库名仅允许字母、数字与下划线"
    ElseIf siteName = "" Or Len(siteName) > 30 Or HasBadSeq(siteName) Then
        stepErr = "站点名称必填、不超过 30 字，且不能包含双引号、换行或 ASP 定界符"
    ElseIf adminName = "" Or Len(adminName) > 20 Or InStr(adminName, "'") > 0 Or InStr(adminName, "&") > 0 Then
        stepErr = "管理员用户名必填、不超过 20 字，且不能包含 ' 与 & 字符"
    ElseIf Len(adminPass) < 6 Or Len(adminPass) > 32 Then
        stepErr = "管理员密码必须为 6-32 位"
    ElseIf adminPass <> adminPass2 Then
        stepErr = "两次输入的管理员密码不一致"
    ElseIf Not DirWritable() Then
        stepErr = "站点目录不可写：请检查 Web 服务器进程对 " & Server.MapPath(".") & " 的写权限后重试"
    Else
        If dbPort = "" Then dbPort = "3306"
        connStr = "Driver=MySQL;Server=" & dbServer & ";Port=" & dbPort & ";Database=" & dbName & ";Uid=" & dbUid & ";Pwd=" & dbPwd & ";"

        ' ---------- 步骤 1：连接数据库（必要时自动建库） ----------
        okConn = TestConn(connStr, stepErr)
        If Not okConn Then
            ' 目标库可能不存在：先连服务器级（无 Database）尝试创建
            stepLog = stepLog & "直接连接 " & Server.HTMLEncode(dbName) & " 失败，尝试自动创建数据库…<br>"
            Dim srvCs, cnSrv
            srvCs = "Driver=MySQL;Server=" & dbServer & ";Port=" & dbPort & ";Uid=" & dbUid & ";Pwd=" & dbPwd & ";"
            If TestConn(srvCs, stepErr) Then
                On Error Resume Next
                Set cnSrv = Server.CreateObject("ADODB.Connection")
                cnSrv.Open srvCs
                cnSrv.Execute "CREATE DATABASE IF NOT EXISTS `" & dbName & "` DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci"
                If Err.Number <> 0 Then
                    stepErr = "自动创建数据库失败：" & Err.Description & "（账号可能无建库权限，请先手工创建数据库 " & Server.HTMLEncode(dbName) & "）"
                    Err.Clear
                End If
                cnSrv.Close
                Set cnSrv = Nothing
                On Error GoTo 0
                If stepErr = "" Then
                    okConn = TestConn(connStr, stepErr)
                    If okConn Then stepLog = stepLog & "数据库 " & Server.HTMLEncode(dbName) & " 已就绪。<br>"
                End If
            End If
        Else
            stepLog = stepLog & "数据库连接测试通过。<br>"
        End If

        ' ---------- 步骤 2：建表 ----------
        If okConn And stepErr = "" Then
            okTables = CreateTables(connStr, stepErr, stepLog)
        End If

        ' ---------- 步骤 3：创建管理员 ----------
        If okTables And stepErr = "" Then
            okAdmin = CreateAdmin(connStr, adminName, adminPass, stepErr, stepLog)
        End If

        ' ---------- 步骤 4：写入 config/site.yaml.asp（站点配置唯一来源） ----------
        If okAdmin And stepErr = "" Then
            Dim yamlText
            yamlText = BuildYamlFile(siteName, dbServer, dbPort, dbName, dbUid, dbPwd)
            On Error Resume Next
            EnsureConfigDir
            If Err.Number <> 0 Then
                stepErr = "创建 config 目录失败：" & Err.Description & "（请检查目录写权限）"
                Err.Clear
            End If
            On Error GoTo 0
            If stepErr = "" Then
                BackupIfExists Server.MapPath("config/site.yaml.asp")
                okCfgFile = SaveUtf8File(Server.MapPath("config/site.yaml.asp"), yamlText)
                If okCfgFile Then
                    stepLog = stepLog & "站点配置已写入 config/site.yaml.asp。<br>"
                Else
                    stepErr = "写入 config/site.yaml.asp 失败（目录权限或验证未通过）——数据库与表已就绪，可手工按上述参数创建配置文件后重跑本向导补全后续步骤"
                End If
            End If
        End If

        ' ---------- 步骤 5：校验 conn.asp / siteinfo.asp 解析模板版本 ----------
        ' 二者为固定代码模板（随发行包分发，升级时可整文件替换而不影响配置）。
        ' 若仍为旧版（连接串/站点名硬编码在文件内），配置不会生效，需先替换。
        If okCfgFile And stepErr = "" Then
            If InStr(ReadUtf8File(Server.MapPath("conn.asp")), "config/site.yaml.asp") = 0 Then
                stepErr = "检测到 conn.asp 为旧版硬编码模板——请先将发行包中的新版 conn.asp 覆盖到站点根目录（配置存于 config/site.yaml.asp，不受覆盖影响），再重跑本向导"
            ElseIf InStr(ReadUtf8File(Server.MapPath("siteinfo.asp")), "config/site.yaml.asp") = 0 Then
                stepErr = "检测到 siteinfo.asp 为旧版硬编码模板——请先将发行包中的新版 siteinfo.asp 覆盖到站点根目录（配置存于 config/site.yaml.asp，不受覆盖影响），再重跑本向导"
            Else
                okTplCheck = True
                stepLog = stepLog & "conn.asp / siteinfo.asp 解析模板校验通过。<br>"
            End If
        End If

        ' ---------- 步骤 6：写安装锁 ----------
        If okTplCheck And stepErr = "" Then
            Dim fsoL, fhL
            On Error Resume Next
            Set fsoL = Server.CreateObject("Scripting.FileSystemObject")
            Set fhL = fsoL.CreateTextFile(lockPath, True)
            fhL.WriteLine "installed=" & Now
            fhL.WriteLine "site=" & siteName
            fhL.Close
            Set fhL = Nothing
            Set fsoL = Nothing
            If Err.Number <> 0 Then
                stepErr = "写入 install.lock 失败：" & Err.Description & "（请手工在站点目录创建 install.lock 空文件以防重复安装）"
                Err.Clear
            Else
                okLock = True
                stepLog = stepLog & "安装锁 install.lock 已生成。<br>"
            End If
            On Error GoTo 0
        End If

        If okLock Then done = True
    End If
End If

' 数据库名白名单（仅字母/数字/下划线——用于反引号 SQL 与连接串）
Function DbNameOk(ByVal s)
    Dim i, ch
    DbNameOk = False
    If s = "" Or Len(s) > 64 Then Exit Function
    For i = 1 To Len(s)
        ch = Mid(s, i, 1)
        If Not ((ch >= "0" And ch <= "9") Or (ch >= "A" And ch <= "Z") Or (ch >= "a" And ch <= "z") Or ch = "_") Then Exit Function
    Next
    DbNameOk = True
End Function

' 建表（6 张，外键依赖决定顺序：doc/doc_old/tags/oauser → doc_tags → doc_reporters）
Function CreateTables(ByVal cs, ByRef errDesc, ByRef log)
    Dim cn, needDocPlain, sql
    CreateTables = False
    errDesc = ""
    On Error Resume Next
    Set cn = Server.CreateObject("ADODB.Connection")
    cn.Open cs
    If Err.Number <> 0 Then
        errDesc = "打开数据库失败：" & Err.Description
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0

    sql = "CREATE TABLE IF NOT EXISTS `doc` (" & _
        "`id` int(11) NOT NULL AUTO_INCREMENT," & _
        "`DocTitle` longtext DEFAULT NULL," & _
        "`DocData` datetime DEFAULT NULL," & _
        "`DocContent` longtext DEFAULT NULL," & _
        "`gjdata` datetime DEFAULT NULL," & _
        "`Reporter` int(11) DEFAULT NULL," & _
        "`modder` int(11) DEFAULT NULL," & _
        "`modtime` datetime DEFAULT NULL," & _
        "`status` bigint(20) DEFAULT NULL," & _
        "`type` bigint(20) DEFAULT NULL," & _
        "`DocPlain` mediumtext GENERATED ALWAYS AS (regexp_replace(regexp_replace(coalesce(`DocContent`,''),'<[^>]+>',' '),'[[:space:]　]+','')) STORED," & _
        "PRIMARY KEY (`id`)" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If ExecDdl(cn, sql, errDesc) Then
        log = log & "表 doc 已就绪（含 DocPlain 生成列，全文搜索加速）。<br>"
    Else
        If InStr(LCase(errDesc), "version") > 0 Or InStr(errDesc, "版本") > 0 Then
            errDesc = "建表 doc 失败：" & errDesc & "——DocPlain 生成列需要 MariaDB 10.0.5+ 或 MySQL 8.0+，请升级数据库后重试"
        Else
            errDesc = "建表 doc 失败：" & errDesc
        End If
        cn.Close
        Set cn = Nothing
        Exit Function
    End If

    sql = "CREATE TABLE IF NOT EXISTS `doc_old` (" & _
        "`id` int(11) NOT NULL AUTO_INCREMENT," & _
        "`DocTitle` longtext DEFAULT NULL," & _
        "`DocData` datetime DEFAULT NULL," & _
        "`DocContent` longtext DEFAULT NULL," & _
        "`gjdata` datetime DEFAULT NULL," & _
        "`Reporter` int(11) DEFAULT NULL," & _
        "`modder` int(11) DEFAULT NULL," & _
        "`modtime` datetime DEFAULT NULL," & _
        "`status` bigint(20) DEFAULT NULL," & _
        "`type` bigint(20) DEFAULT NULL," & _
        "PRIMARY KEY (`id`)" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If Not ExecDdl(cn, sql, errDesc) Then
        errDesc = "建表 doc_old 失败：" & errDesc
        cn.Close
        Set cn = Nothing
        Exit Function
    End If
    log = log & "表 doc_old 已就绪。<br>"

    sql = "CREATE TABLE IF NOT EXISTS `tags` (" & _
        "`id` int(11) NOT NULL AUTO_INCREMENT," & _
        "`name` varchar(50) NOT NULL," & _
        "`color` varchar(7) NOT NULL DEFAULT '#E5ECF9'," & _
        "PRIMARY KEY (`id`)," & _
        "UNIQUE KEY `uq_tags_name` (`name`)" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If Not ExecDdl(cn, sql, errDesc) Then
        errDesc = "建表 tags 失败：" & errDesc
        cn.Close
        Set cn = Nothing
        Exit Function
    End If
    log = log & "表 tags 已就绪。<br>"

    sql = "CREATE TABLE IF NOT EXISTS `oauser` (" & _
        "`id` int(11) NOT NULL AUTO_INCREMENT," & _
        "`urole` varchar(50) DEFAULT NULL," & _
        "`username` varchar(20) DEFAULT NULL," & _
        "`password` varchar(225) DEFAULT NULL," & _
        "`sec_q` varchar(100) DEFAULT NULL," & _
        "`sec_a` varchar(225) DEFAULT NULL," & _
        "`sflk` bit(1) DEFAULT NULL," & _
        "PRIMARY KEY (`id`)" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If Not ExecDdl(cn, sql, errDesc) Then
        errDesc = "建表 oauser 失败：" & errDesc
        cn.Close
        Set cn = Nothing
        Exit Function
    End If
    log = log & "表 oauser 已就绪。<br>"

    sql = "CREATE TABLE IF NOT EXISTS `doc_tags` (" & _
        "`doc_id` int(11) NOT NULL," & _
        "`tags_id` int(11) NOT NULL," & _
        "PRIMARY KEY (`doc_id`,`tags_id`)," & _
        "KEY `FK_doc_tags_tags` (`tags_id`)," & _
        "CONSTRAINT `FK_doc_tags_t_doc` FOREIGN KEY (`doc_id`) REFERENCES `doc` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION," & _
        "CONSTRAINT `FK_doc_tags_tags` FOREIGN KEY (`tags_id`) REFERENCES `tags` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If Not ExecDdl(cn, sql, errDesc) Then
        errDesc = "建表 doc_tags 失败：" & errDesc
        cn.Close
        Set cn = Nothing
        Exit Function
    End If
    log = log & "表 doc_tags 已就绪（稿件-标签级联关联）。<br>"

    ' doc_reporters：一稿多记者绑定与分别打分（稿件×记者粒度）。
    ' 主记者（doc.Reporter）恒有一条对应绑定；旧系统单人计分列 doc.score 如随
    ' 旧数据带入，由运行时自适应层（docplain.asp）自动迁移至本表后移除。
    ' DDL 与 docplain.asp 完全一致——两路径（全新安装/运行时补建）产物同构
    sql = "CREATE TABLE IF NOT EXISTS `doc_reporters` (" & _
        "`doc_id` int(11) NOT NULL," & _
        "`user_id` int(11) NOT NULL," & _
        "`score` decimal(4,1) DEFAULT NULL," & _
        "PRIMARY KEY (`doc_id`,`user_id`)," & _
        "KEY `FK_dr_user` (`user_id`)," & _
        "CONSTRAINT `FK_dr_doc` FOREIGN KEY (`doc_id`) REFERENCES `doc` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION," & _
        "CONSTRAINT `FK_dr_user` FOREIGN KEY (`user_id`) REFERENCES `oauser` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION" & _
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    If Not ExecDdl(cn, sql, errDesc) Then
        errDesc = "建表 doc_reporters 失败：" & errDesc
        cn.Close
        Set cn = Nothing
        Exit Function
    End If
    log = log & "表 doc_reporters 已就绪（一稿多记分别打分）。<br>"

    cn.Close
    Set cn = Nothing
    CreateTables = True
End Function

' 执行单条 DDL（IF NOT EXISTS 幂等：已存在视为成功）
Function ExecDdl(ByVal cn, ByVal sql, ByRef errDesc)
    On Error Resume Next
    cn.Execute sql
    If Err.Number <> 0 Then
        errDesc = Err.Description & "（0x" & Hex(Err.Number) & "）"
        Err.Clear
        ExecDdl = False
    Else
        ExecDdl = True
    End If
    On Error GoTo 0
End Function

' 创建管理员：空表直接插入；已有同名用户报错；有其他数据但无同名时追加管理员
Function CreateAdmin(ByVal cs, ByVal aName, ByVal aPass, ByRef errDesc, ByRef log)
    Dim cn, rs, cnt, cntSame
    CreateAdmin = False
    errDesc = ""
    On Error Resume Next
    Set cn = Server.CreateObject("ADODB.Connection")
    cn.Open cs
    If Err.Number <> 0 Then
        errDesc = "打开数据库失败：" & Err.Description
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0

    Set rs = cn.Execute("SELECT COUNT(*) AS cnt FROM oauser")
    cnt = CLng(rs("cnt") & "")
    rs.Close
    Set rs = cn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE username=" & SqlStr(aName))
    cntSame = CLng(rs("cnt") & "")
    rs.Close
    Set rs = Nothing

    If cntSame > 0 Then
        errDesc = "用户名「" & Server.HTMLEncode(aName) & "」已存在于该数据库（共 " & cnt & " 个用户）。"
        errDesc = errDesc & "若这是其他站点的数据，请更换数据库名后重装；若确属本站重装，请改用其他管理员用户名。"
        cn.Close
        Set cn = Nothing
        Exit Function
    End If

    On Error Resume Next
    cn.Execute "INSERT INTO oauser (username, password, urole) VALUES (" & SqlStr(aName) & ", " & SqlStr(PwHash(aPass)) & ", N'管理员')"
    If Err.Number <> 0 Then
        errDesc = "创建管理员失败：" & Err.Description
        Err.Clear
    Else
        log = log & "管理员账号「" & Server.HTMLEncode(aName) & "」已创建（第 " & (cnt + 1) & " 个用户）。<br>"
        CreateAdmin = True
    End If
    On Error GoTo 0
    cn.Close
    Set cn = Nothing
End Function
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "站点安装向导" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/install.css">
</head>
<body>
<section class="hero install-hero is-flex is-align-items-center">
  <div class="container px-4 py-5">
    <div class="install-card">

      <% ' 品牌头：WordPress 徽标位（安装前站点名未定，用系统通用名） %>
      <div class="has-text-centered mb-4">
        <span class="icon is-large has-text-white install-state-icon"><i data-lucide="newspaper"></i></span>
        <p class="install-brand-name">融媒体稿件系统</p>
      </div>

<% If installed Then %>
      <div class="box">
        <div class="has-text-centered mb-3">
          <span class="icon is-large has-text-warning install-state-icon"><i data-lucide="lock"></i></span>
          <h1 class="title is-4 mt-3 mb-1">本站已安装</h1>
          <p class="subtitle is-6 has-text-grey mb-0">检测到本站已完成初始化，安装向导已锁定。</p>
        </div>
        <hr class="my-3">
        <div class="content is-size-6">
          <ul class="mb-2">
            <li>如需进入系统，请前往 <a href="login.asp">登录页</a>。</li>
            <li>如确需重新安装（将覆盖现有配置与数据结构），请先删除站点目录下的
                <code>install.lock</code> 与 <code>install.asp</code>，再上传全新安装包。</li>
          </ul>
        </div>
<% If FsoFileExists(lockPath) Then %>
        <p class="help has-text-grey mb-0">install.lock 生成于安装之时，是防重复安装的保护锁。</p>
<% Else %>
        <div class="notification is-warning is-light py-2 mb-0">
          检测到现有数据库中已存在用户数据（未找到 install.lock），为防误装覆盖已拒绝执行。
        </div>
<% End If %>
      </div>

<% ElseIf done Then %>
      <div class="box">
        <div class="has-text-centered mb-3">
          <span class="icon is-large has-text-success install-state-icon"><i data-lucide="circle-check-big"></i></span>
          <h1 class="title is-4 mt-3 mb-1">安装完成！</h1>
          <p class="subtitle is-6 has-text-grey mb-0">全部步骤已成功执行，站点已就绪。</p>
        </div>
        <hr class="my-3">
        <div class="notification is-success is-light py-2 is-size-6"><%=stepLog%></div>
        <div class="content is-size-6 mt-3">
          <p class="has-text-weight-bold mb-1">接下来，建议按以下顺序开始使用：</p>
          <ol class="mb-2">
            <li>用刚创建的管理员账号<a href="login.asp"><strong>登录系统</strong></a>；</li>
            <li>在「管理中心 → 用户管理」添加记者、编辑等账号（各自首次可在「个人信息」改密）；</li>
            <li>在「管理中心 → 标签管理」建立常用稿件标签；</li>
            <li>到「稿件库」上传第一篇稿件（标题旁的上传按钮）；</li>
            <li>需要时在「管理中心 → 站点信息」调整站点名称与数据库连接。</li>
            <li>如需导入旧系统数据：导入后在「管理中心 → 迁移数据体检」一键完成结构增补与数据转换（缺失字段补建、单人记者数据转绑定表、悬空主记者自愈）。</li>
          </ol>
        </div>
        <div class="notification is-warning is-light py-2 is-size-6">
          <strong>安全收尾：</strong>请立即删除站点目录下的 <code>install.asp</code>（install.lock 已防止重复安装，
          但删除本文件可彻底消除风险）。
        </div>
        <a class="button is-link is-fullwidth mt-2" href="login.asp">前往登录 →</a>
      </div>

<% Else %>
<%
Dim compConn, compStream, compFso, dirOk, probeMsg
compConn = CompOk("ADODB.Connection")
compStream = CompOk("ADODB.Stream")
compFso = CompOk("Scripting.FileSystemObject")
dirOk = DirWritable()
%>
      <div class="box">
        <h1 class="title is-4 mb-1">站点安装向导</h1>
        <p class="subtitle is-6 has-text-grey mb-0">备好数据库连接信息，一分钟完成安装。</p>
      </div>

<% If stepErr <> "" Then %>
      <div class="notification is-danger is-light is-size-6">
        <strong>安装未完成：</strong><%=stepErr%><br>
        <span class="has-text-grey">已完成的步骤不受影响，修正后重新提交即可继续。</span>
      </div>
<% End If %>

      <% ' 分节卡片一：环境自检（紧凑行 + 汇总徽标，全部通过时弱化呈现） %>
      <div class="box">
        <h2 class="title is-6 mb-2 is-flex is-align-items-center">
          环境自检
          <% If (compConn And compStream And compFso And dirOk) Then %>
          <span class="tag is-success is-light ml-2">4/4 通过</span>
          <% Else %>
          <span class="tag is-danger is-light ml-2">存在未通过项</span>
          <% End If %>
        </h2>
        <div class="install-check">
          <span class="install-check-state has-text-<%If compConn Then%>success<%Else%>danger<%End If%>"><i data-lucide="<%If compConn Then%>circle-check<%Else%>circle-x<%End If%>"></i></span>
          <span>数据库连接组件（ADODB.Connection）</span>
        </div>
        <div class="install-check">
          <span class="install-check-state has-text-<%If compStream Then%>success<%Else%>danger<%End If%>"><i data-lucide="<%If compStream Then%>circle-check<%Else%>circle-x<%End If%>"></i></span>
          <span>文件流组件（ADODB.Stream）</span>
        </div>
        <div class="install-check">
          <span class="install-check-state has-text-<%If compFso Then%>success<%Else%>danger<%End If%>"><i data-lucide="<%If compFso Then%>circle-check<%Else%>circle-x<%End If%>"></i></span>
          <span>文件系统组件（FileSystemObject）</span>
        </div>
        <div class="install-check">
          <span class="install-check-state has-text-<%If dirOk Then%>success<%Else%>danger<%End If%>"><i data-lucide="<%If dirOk Then%>circle-check<%Else%>circle-x<%End If%>"></i></span>
          <span>站点目录写权限</span>
        </div>
<% If Not (compConn And compStream And compFso And dirOk) Then %>
        <div class="notification is-danger is-light py-2 mt-2 mb-0 is-size-7">
          存在未通过的自检项，暂时无法安装：请确认服务器已启用相应组件、
          Web 进程对站点目录（<%=Server.MapPath(".")%>）具有写权限后刷新本页。
        </div>
<% End If %>
      </div>

<% If (compConn And compStream And compFso And dirOk) Then %>
      <form method="post" action="install.asp?act=run">
        <% ' 分节卡片二：数据库连接 %>
        <div class="box">
          <h2 class="title is-6 mb-3 is-flex is-align-items-center"><span class="install-step">1</span>数据库连接</h2>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="db_server">服务器</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="db_server" name="db_server" value="<%=Server.HTMLEncode(dbServer & "")%>" placeholder="通常为 127.0.0.1" required></div>
              <p class="help mb-0">数据库服务器地址，本机安装保持默认即可。</p>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="db_port">端口</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="db_port" name="db_port" value="<%=Server.HTMLEncode(dbPort & "")%>" placeholder="3306"></div>
              <p class="help mb-0">MySQL/MariaDB 端口，默认 3306。</p>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="db_name">数据库名</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="db_name" name="db_name" value="<%=Server.HTMLEncode(dbName & "")%>" placeholder="如：gjxt" required></div>
              <p class="help mb-0">数据库不存在时将自动创建（需账号有建库权限）。</p>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="db_uid">用户名</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="db_uid" name="db_uid" value="<%=Server.HTMLEncode(dbUid & "")%>" placeholder="如：root" required></div>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="db_pwd">密码</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="password" id="db_pwd" name="db_pwd" autocomplete="new-password" placeholder="数据库账号密码"></div>
              <p class="help mb-0">仅用于写入站点配置文件，不会明文展示。</p>
            </div></div>
          </div>
        </div>

        <% ' 分节卡片三：站点信息 %>
        <div class="box">
          <h2 class="title is-6 mb-3 is-flex is-align-items-center"><span class="install-step">2</span>站点信息</h2>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="site_name">站点名称</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="site_name" name="site_name" maxlength="30" value="<%=Server.HTMLEncode(siteName & "")%>" placeholder="如：XX县融媒体中心稿件系统" required></div>
              <p class="help mb-0">显示在导航栏与登录页，安装后可在「管理中心 → 站点信息」修改。</p>
            </div></div>
          </div>
        </div>

        <% ' 分节卡片四：管理员账号 %>
        <div class="box">
          <h2 class="title is-6 mb-3 is-flex is-align-items-center"><span class="install-step">3</span>管理员账号</h2>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="admin_name">用户名</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="text" id="admin_name" name="admin_name" maxlength="20" value="<%=Server.HTMLEncode(adminName & "")%>" placeholder="如：admin" required></div>
              <p class="help mb-0">用于登录管理中心，不超过 20 字。</p>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="admin_pass">密码</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="password" id="admin_pass" name="admin_pass" maxlength="32" autocomplete="new-password" placeholder="6-32 位" required></div>
            </div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-normal"><label class="label" for="admin_pass2">确认密码</label></div>
            <div class="field-body"><div class="field">
              <div class="control"><input class="input" type="password" id="admin_pass2" name="admin_pass2" maxlength="32" autocomplete="new-password" placeholder="再次输入密码" required></div>
              <p class="help mb-0">请牢记该密码，首次登录后可在「个人信息」修改。</p>
            </div></div>
          </div>
        </div>

        <button class="button is-link is-medium is-fullwidth" type="submit"
          data-confirm="将连接数据库并初始化数据表、写入配置文件，确认开始安装？">
          <span class="icon is-small"><i data-lucide="rocket"></i></span><span>开始安装</span>
        </button>
        <p class="help has-text-grey mt-2">
          安装过程：连接数据库（不存在时自动建库）→ 创建数据表 → 创建管理员 →
          写入 config/site.yaml.asp（站点配置唯一来源）→ 校验解析模板 → 写入安装锁。
          现有同名配置文件会自动备份为 *.bak.asp。
        </p>
      </form>
<% End If %>
<% End If %>

    </div>
    <p class="has-text-centered is-size-7 mt-3 install-foot">融媒体稿件系统 · 安装向导</p>
  </div>
</section>
</body>
</html>
