<% @language="vbscript" %>
<!--#include file="md5.inc" -->
<%
' install.asp — 站点安装向导（单页 · WordPress 式 5 分钟安装）
' 自足运行：不 include conn.asp/siteinfo.asp（二者可能尚不存在或无效），
' 全部工具函数（SQL 转义、UTF-8 读写、备份、安全替换）内置于本页。
'
' 流程：
'   1. 已安装判定（install.lock 存在，或现有 conn.asp 可连库且 oauser 有数据）→ 拒绝重装
'   2. 环境自检（组件可用性 + 目录写权限）→ 安装表单（数据库 / 站点名称 / 管理员账号）
'   3. 提交后依序执行：连接并按需建库 → 建表（6 张，含 DocPlain 生成列与
'      doc_reporters 计分绑定表）→ 创建管理员 → 安全写入 conn.asp / siteinfo.asp →
'      写 install.lock
'   4. 完成页：登录入口 + 新站引导清单 + 安全提示（删除 install.asp）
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

' 已安装深度判定：现有 conn.asp 能连库且 oauser 表有数据
' （install.lock 缺失时的兜底防线，防止已部署站点被任何人重装覆盖）
Function DetectInstalledByConn()
    Dim txt, cs, srv, port, dbn, uid, pwd, cn, rs, cnt
    DetectInstalledByConn = False
    txt = ReadUtf8File(Server.MapPath("conn.asp"))
    If txt = "" Or Len(txt) < 60 Then Exit Function
    srv = CfgVal(txt, "Server")
    port = CfgVal(txt, "Port")
    dbn = CfgVal(txt, "Database")
    uid = CfgVal(txt, "Uid")
    pwd = CfgVal(txt, "Pwd")
    If srv = "" Or dbn = "" Or uid = "" Then Exit Function
    If port = "" Then port = "3306"
    cs = "Driver=MySQL;Server=" & srv & ";Port=" & port & ";Database=" & dbn & ";Uid=" & uid & ";Pwd=" & pwd & ";"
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
Dim okConn, okTables, okAdmin, okConnFile, okSiteFile, okLock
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

        ' ---------- 步骤 4：写入 conn.asp ----------
        If okAdmin And stepErr = "" Then
            Dim connText
            connText = "<%" & vbCrLf & _
                "Option Explicit" & vbCrLf & _
                "' 连接参数说明：Driver=MySQL 为 Windows ODBC 驱动写法；若站点迁移到" & vbCrLf & _
                "' Linux（AxonASP），请按其文档调整此行驱动前缀（其余参数不变），仅改本文件即可。" & vbCrLf & _
                "Dim conn, connReady" & vbCrLf & _
                "' pageTitle：各页 <head> 引用 pagehead.asp（公共头）前赋值的页面标题；" & vbCrLf & _
                "' 在此统一声明以满足页面级 Option Explicit（含 conn.asp 的所有页面均生效）。" & vbCrLf & _
                "Dim pageTitle" & vbCrLf & _
                "connReady = False" & vbCrLf & _
                "On Error Resume Next" & vbCrLf & _
                "Set conn = Server.CreateObject(""ADODB.Connection"")" & vbCrLf & _
                "conn.ConnectionString =  ""Driver=MySQL;Server=" & dbServer & ";Port=" & dbPort & _
                ";Database=" & dbName & ";Uid=" & dbUid & ";Pwd=" & dbPwd & ";""" & vbCrLf & _
                "conn.Open" & vbCrLf & _
                "If Err.Number = 0 Then connReady = True" & vbCrLf & _
                "On Error GoTo 0" & vbCrLf & "%" & ">" & vbCrLf
            BackupIfExists Server.MapPath("conn.asp")
            okConnFile = SaveUtf8File(Server.MapPath("conn.asp"), connText)
            If okConnFile Then
                stepLog = stepLog & "数据库配置已写入 conn.asp。<br>"
            Else
                stepErr = "写入 conn.asp 失败（目录权限或验证未通过）——数据库与表已就绪，可手工按上述参数创建 conn.asp 后重跑本向导补全后续步骤"
            End If
        End If

        ' ---------- 步骤 5：写入 siteinfo.asp ----------
        If okConnFile And stepErr = "" Then
            Dim siteText
            siteText = "<%" & vbCrLf & _
                "' siteinfo.asp — 站点信息常量（UTF-8 无 BOM）" & vbCrLf & _
                "' 由 管理中心 → 站点信息（admin_site.asp）自动生成改写；" & vbCrLf & _
                "' 手工修改本文件同样立即生效。改写前自动备份。" & vbCrLf & _
                "' SITE_NAME 用于：顶部导航品牌名（nav.asp）、登录页标题（login.asp）。" & vbCrLf & _
                "Const SITE_NAME = """ & siteName & """" & vbCrLf & "%" & ">" & vbCrLf
            BackupIfExists Server.MapPath("siteinfo.asp")
            okSiteFile = SaveUtf8File(Server.MapPath("siteinfo.asp"), siteText)
            If okSiteFile Then
                stepLog = stepLog & "站点名称已写入 siteinfo.asp。<br>"
            Else
                stepErr = "写入 siteinfo.asp 失败——可稍后在 管理中心 → 站点信息 中重试"
            End If
        End If

        ' ---------- 步骤 6：写安装锁 ----------
        If okSiteFile And stepErr = "" Then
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
        "`ID` int(11) NOT NULL AUTO_INCREMENT," & _
        "`用户类别` varchar(50) DEFAULT NULL," & _
        "`用户名` varchar(20) DEFAULT NULL," & _
        "`密码` varchar(225) DEFAULT NULL," & _
        "`单位` varchar(50) DEFAULT NULL," & _
        "`密保问题` varchar(100) DEFAULT NULL," & _
        "`密保答案` varchar(225) DEFAULT NULL," & _
        "`sflk` bit(1) DEFAULT NULL," & _
        "`sfqf` bit(1) DEFAULT NULL," & _
        "PRIMARY KEY (`ID`)" & _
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
    Set rs = cn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE 用户名=" & SqlStr(aName))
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
    cn.Execute "INSERT INTO oauser (用户名, 密码, 用户类别) VALUES (" & SqlStr(aName) & ", " & SqlStr(UCase(md5(aPass))) & ", N'管理员')"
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
<style>
  .install-hero { min-height: 100vh; background: linear-gradient(135deg, #1a5fb4 0%, #3584e4 60%, #62a0ea 100%); }
  .install-card { max-width: 640px; margin: 0 auto; }
  .icon svg { width: 100%; height: 100%; stroke-width: 2; }
</style>
</head>
<body>
<section class="hero install-hero is-flex is-align-items-center">
  <div class="container px-4 py-5">
    <div class="install-card">

<% If installed Then %>
      <div class="box">
        <h1 class="title is-4 mb-1">本站已安装</h1>
        <p class="subtitle is-6 has-text-grey">检测到本站已完成初始化，安装向导已锁定。</p>
        <hr class="my-3">
        <div class="content is-size-6">
          <ul class="mb-2">
            <li>如需进入系统，请前往 <a href="login.asp">登录页</a>。</li>
            <li>如确需重新安装（将覆盖现有配置与数据结构），请先删除站点目录下的
                <code>install.lock</code> 与 <code>install.asp</code>，再上传全新安装包。</li>
          </ul>
        </div>
<% If FsoFileExists(lockPath) Then %>
        <p class="help has-text-grey">install.lock 生成于安装之时，是防重复安装的保护锁。</p>
<% Else %>
        <div class="notification is-warning is-light py-2">
          检测到现有数据库中已存在用户数据（未找到 install.lock），为防误装覆盖已拒绝执行。
        </div>
<% End If %>
      </div>

<% ElseIf done Then %>
      <div class="box">
        <h1 class="title is-4 mb-1 has-text-success">安装完成！</h1>
        <p class="subtitle is-6 has-text-grey">全部步骤已成功执行，站点已就绪。</p>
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
        <p class="subtitle is-6 has-text-grey">填好以下信息，一分钟完成安装。</p>
        <hr class="my-3">
<% If stepErr <> "" Then %>
        <div class="notification is-danger is-light py-2 is-size-6">
          <strong>安装未完成：</strong><%=stepErr%><br>
          <span class="has-text-grey">已完成的步骤不受影响，修正后重新提交即可继续。</span>
        </div>
<% End If %>

        <p class="heading mb-1">环境自检</p>
        <table class="table is-fullwidth is-narrow mb-3">
          <tbody>
            <tr><td>数据库连接组件（ADODB.Connection）</td>
                <td class="has-text-right"><%If compConn Then%><span class="tag is-success">通过</span><%Else%><span class="tag is-danger">不可用</span><%End If%></td></tr>
            <tr><td>文件流组件（ADODB.Stream）</td>
                <td class="has-text-right"><%If compStream Then%><span class="tag is-success">通过</span><%Else%><span class="tag is-danger">不可用</span><%End If%></td></tr>
            <tr><td>文件系统组件（FileSystemObject）</td>
                <td class="has-text-right"><%If compFso Then%><span class="tag is-success">通过</span><%Else%><span class="tag is-danger">不可用</span><%End If%></td></tr>
            <tr><td>站点目录写权限</td>
                <td class="has-text-right"><%If dirOk Then%><span class="tag is-success">通过</span><%Else%><span class="tag is-danger">不可写</span><%End If%></td></tr>
          </tbody>
        </table>
<% If Not (compConn And compStream And compFso And dirOk) Then %>
        <div class="notification is-danger is-light py-2 is-size-6">
          存在未通过的自检项，暂时无法安装：请确认服务器已启用相应组件、
          Web 进程对站点目录（<%=Server.MapPath(".")%>）具有写权限后刷新本页。
        </div>
<% Else %>
        <form method="post" action="install.asp?act=run">
          <p class="heading mb-1">第一步 · 数据库</p>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="db_server">服务器</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="db_server" name="db_server" value="<%=Server.HTMLEncode(dbServer & "")%>" placeholder="通常为 127.0.0.1" required>
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="db_port">端口</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="db_port" name="db_port" value="<%=Server.HTMLEncode(dbPort & "")%>" placeholder="3306">
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="db_name">数据库名</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="db_name" name="db_name" value="<%=Server.HTMLEncode(dbName & "")%>" placeholder="不存在时将自动创建（需账号有权限）" required>
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="db_uid">用户名</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="db_uid" name="db_uid" value="<%=Server.HTMLEncode(dbUid & "")%>" required>
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="db_pwd">密码</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="password" id="db_pwd" name="db_pwd" autocomplete="new-password" placeholder="数据库账号密码">
            </div></div></div>
          </div>

          <p class="heading mb-1 mt-4">第二步 · 站点信息</p>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="site_name">站点名称</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="site_name" name="site_name" maxlength="30" value="<%=Server.HTMLEncode(siteName & "")%>" placeholder="显示在导航栏与登录页，如：XX县融媒体中心稿件系统" required>
            </div></div></div>
          </div>

          <p class="heading mb-1 mt-4">第三步 · 管理员账号</p>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="admin_name">用户名</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="text" id="admin_name" name="admin_name" maxlength="20" value="<%=Server.HTMLEncode(adminName & "")%>" placeholder="如：admin" required>
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="admin_pass">密码</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="password" id="admin_pass" name="admin_pass" maxlength="32" autocomplete="new-password" placeholder="6-32 位" required>
            </div></div></div>
          </div>
          <div class="field is-horizontal">
            <div class="field-label is-small"><label class="label is-small" for="admin_pass2">确认密码</label></div>
            <div class="field-body"><div class="field"><div class="control">
              <input class="input is-small" type="password" id="admin_pass2" name="admin_pass2" maxlength="32" autocomplete="new-password" placeholder="再次输入密码" required>
            </div></div></div>
          </div>

          <button class="button is-link is-fullwidth mt-3" type="submit"
            onclick="return confirm('将连接数据库并初始化数据表、写入配置文件，确认开始安装？')">
            <span class="icon is-small"><i data-lucide="rocket"></i></span><span>开始安装</span>
          </button>
          <p class="help has-text-grey mt-2">
            安装过程：连接数据库（不存在时自动建库）→ 创建数据表 → 创建管理员 →
            生成 conn.asp / siteinfo.asp → 写入安装锁。现有同名配置文件会自动备份为 *.bak.asp。
          </p>
        </form>
<% End If %>
      </div>
<% End If %>

    </div>
    <p class="has-text-centered is-size-7 mt-3" style="color: rgba(255,255,255,.75);">融媒体稿件系统 · 安装向导</p>
  </div>
</section>
</body>
</html>
