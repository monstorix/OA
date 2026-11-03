<%
Option Explicit
' conn.asp — 数据库连接与配置装载（固定解析模板，升级无需改写本文件）
' 配置唯一来源：config/site.yaml.asp（YAML 子集、ASP 壳护持，防口令泄露）。
' 职责：解析配置 → 打开数据库连接 → 声明 pageTitle（满足页面级 Option
' Explicit）。站点名称 SITE_NAME 由 siteinfo.asp 装载（本页不涉及）。
' 数据库连接来自引擎配置（axonasp.toml [g3db] 或 MYSQL_* 环境变量，见 g3conn.asp 的 OpenFromEnv）；
' 本文件仍保留 CFG_* 与 ADODB 回退代码，但 yaml 已不再写入这些参数（见 config/site.yaml.asp 说明），
' 故 database.adodb 缺省兜底为 off。

' ================= 浏览器门禁：IE 内核统一送往承接页 =================
' 本系统前端（Bulma 1 / WangEditor / Lucide）均不支持 IE，IE 下样式与
' 功能皆不可用，故在此（全站最早的公共入口）直接拦截：IE 内核请求一律
' 跳转 legacy.asp 引导页，用户须更换 Chrome/Firefox/Edge 等现代浏览器。
' 置于本页最顶部，写操作（POST）在触碰数据库前即被转向。
' 识别口径与 legacy.asp 一致：MSIE（IE10 及以下）+ Trident（IE11）；
' Chrome/Firefox/Edge UA 均不含两者，不受影响。legacy.asp 本身不含本
' 文件，不存在回环跳转。
Dim ieGateUA
ieGateUA = Request.ServerVariables("HTTP_USER_AGENT") & ""
If InStr(1, ieGateUA, "MSIE", 1) > 0 Or InStr(1, ieGateUA, "Trident", 1) > 0 Then
    Response.Redirect "legacy.asp"
    Response.End
End If

Dim conn, connReady, connOpen
Dim pageTitle
Dim adodbLazy
Dim CFG_DRIVER, CFG_SERVER, CFG_PORT, CFG_DB, CFG_USER, CFG_PASS
Dim adodbMode
Dim cfgZRaw, cfgZSec, cfgZRows, cfgZRow, cfgZPos, cfgZKey, cfgZVal, cfgZI
Dim cfgZIndent, cfgZTrim2

' 【CONN_MODE Stage A】ADODB 惰性打开：页面在 include 本文件之前置
' adodbLazy = True 即 opting-in——conn 不再每请求打开，首次 conn.Execute
' 前须经 EnsureConn 现场建连；释放点统一 CloseConn（connOpen 守卫）。
' 默认（未置标志）保持 eager 行为：包含即打开，与历史语义完全一致。
' 页面 opt-in 前提：全部 conn.Execute 都在 EnsureConn 之后、全部释放
' 走 CloseConn，并完成强制回退演练（g3Ready=False 走全站回退分支）。
' 【CONN_MODE Stage B2】yaml database.adodb: eager（默认）| off。
' off = ADODB 全面退役：conn 为响亮失败 stub（任何 Execute 即 Err.Raise），
' connReady=配置就绪（G3DB 承担实际访问），EnsureConn/CloseConn 自动旁路。
' off 前置条件：全站无未迁移的 ADODB 触点（B1 已完成），并以反向演练验证。
connOpen = False
Class AdodbOffStub
    Public Sub Execute(ByVal sql)
        Err.Raise 5, "ADODB-Off", "database.adodb: off —— 页面触达 ADODB 回退分支"
    End Sub
    Public Sub Open
        Err.Raise 5, "ADODB-Off", "database.adodb: off"
    End Sub
    Public Sub Close
    End Sub
    Public Property Let CommandTimeout(ByVal v)
    End Property
    Public Property Get CommandTimeout
        CommandTimeout = 0
    End Property
End Class
' 共用的对象创建入口：引擎在并发下会间歇性 CreateObject 失败
' （"Invalid class string" 0x800401E3，引擎级；09-20 曾在 ADODB.Stream 上 root-cause，
'  修法即「重试 3 次」——本函数把同一做法提为全站可用的助手）。
' 三次仍失败时返回 Nothing，调用方沿用各自既有的失败分支（不引入新的错误语义）。
' 仅热路径（每请求必经处）建议使用；一次性页面路径无需包裹。
Function Crt(ByVal progId)
    Dim i, o
    Set Crt = Nothing
    For i = 1 To 3
        On Error Resume Next
        Err.Clear
        Set o = Server.CreateObject(progId)
        If Err.Number = 0 Then
            If Not o Is Nothing Then
                On Error GoTo 0
                Set Crt = o
                Exit Function
            End If
        End If
        Err.Clear
        On Error GoTo 0
    Next
End Function

Sub EnsureConn()
    If connOpen Or adodbMode = "off" Then Exit Sub
    ' 【引擎级并发 flaky】本子程序是全站建连的唯一入口（eager：include 即调），
    ' 一次 CreateObject 间歇失败 = 该请求 500（生产实测日志 L89 即本处 CreateObject）。
    ' 故照 CfgReadText 的既有做法重试 3 次；三次仍失败则保持原
    ' 「connOpen/connReady=False」语义，页面按各自既有 fallback 分支处理。
    Dim attempt
    For attempt = 1 To 3
        On Error Resume Next
        Err.Clear
        Set conn = Server.CreateObject("ADODB.Connection")
        conn.ConnectionString = CFG_DRIVER & ";Server=" & CFG_SERVER & ";Port=" & CFG_PORT & _
            ";Database=" & CFG_DB & ";Uid=" & CFG_USER & ";Pwd=" & CFG_PASS & ";"
        conn.Open
        If Err.Number = 0 Then
            connOpen = True
            connReady = True
        Else
            Err.Clear
            connOpen = False
            connReady = False
        End If
        On Error GoTo 0
        If connOpen Then Exit Sub
    Next
End Sub
Sub CloseConn()
    If connOpen Then
        On Error Resume Next
        conn.Close
        If Err.Number <> 0 Then Err.Clear
        On Error GoTo 0
        connOpen = False
    End If
    Set conn = Nothing
End Sub

' 读取 UTF-8 文本（ADODB.Stream；FSO 不支持 UTF-8）。
' 并发请求同时读同一文件时偶发共享冲突（流打开失败 → 返回空），
' 内建 3 次即时重试抑制瞬时故障
Function CfgReadText(ByVal path)
    Dim st, attempt, g3f
    CfgReadText = ""
    ' 【原生库迁移 G3Files】引擎原生 Read 优先（无 ADODB.Stream 的并发共享
    ' 冲突问题）；不可用或读取失败（返回空串，G3Files.Read 的失败语义）时
    ' 回退旧 Stream 三次重试路径，两路失败语义一致
    On Error Resume Next
    Err.Clear
    Set g3f = Server.CreateObject("G3Files")
    If Err.Number = 0 Then
        CfgReadText = g3f.Read(path, "utf-8")
    End If
    Err.Clear
    On Error GoTo 0
    If CfgReadText <> "" Then Exit Function
    For attempt = 1 To 3
        On Error Resume Next
        Err.Clear
        Set st = Server.CreateObject("ADODB.Stream")
        st.Type = 2
        st.Charset = "utf-8"
        st.Open
        st.LoadFromFile path
        If Err.Number = 0 Then CfgReadText = st.ReadText
        st.Close
        Set st = Nothing
        On Error GoTo 0
        If CfgReadText <> "" Then Exit Function
    Next
End Function

' 原始 yaml 文本获取（Application 缓存 + 文件 mtime 版本戳）：
' 并发请求下 Stream 读盘偶发失败（见上），若每次请求都读盘，失败时将导致
' conn 对象缺失、全站 Object required —— 故：
'   1. mtime 未变化时直接命中 Application 缓存，完全不触碰文件；
'   2. mtime 变化（首次请求/配置被改写）才经 CfgReadText（重试 3 次重读；
'   3. 重读失败时沿用最近一次成功缓存（瞬时故障不致全站断连）。
' 并发安全（生产 fatal 整改）：Application 是全进程共享 map，引擎层锁覆盖
' 不完备，无锁写在并发请求下可触发 Go fatal "concurrent map iteration and
' map write" 并致进程崩溃重启。因此：常态路径只读；重读文件在锁外（文件
' IO 慢，勿占全局锁）；仅写入时持 Application.Lock 并双检（他请求可能已
' 抢先写入同版本），锁内不得 Redirect/End（手册明示会冻结锁对象）。
' 未含 conn 的公开页（login/notfound）由 siteinfo.asp 的同口径镜像实现
Function SiteYamlRaw()
    Dim fso, f, ver, fresh
    SiteYamlRaw = Application("site_yaml_raw") & ""
    On Error Resume Next
    Err.Clear
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    Set f = fso.GetFile(Server.MapPath("config/site.yaml.asp"))
    ver = f.DateLastModified & ""
    Set f = Nothing
    Set fso = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function   ' 元数据不可得：沿用缓存（可能为空 → 调用方走缺省）
    End If
    On Error GoTo 0
    If ver = Application("site_yaml_ver") & "" Then Exit Function  ' 命中缓存
    fresh = CfgReadText(Server.MapPath("config/site.yaml.asp"))
    If fresh = "" Then Exit Function    ' 重读失败：保留原缓存
    Application.Lock
    If Application("site_yaml_ver") & "" <> ver Then
        Application("site_yaml_raw") = fresh
        Application("site_yaml_ver") = ver
    End If
    Application.Unlock
    SiteYamlRaw = Application("site_yaml_raw") & ""
End Function

' 缺省兜底（yaml 缺失/损坏时：connReady=False 引导安装向导，页面不 500）
CFG_DRIVER = "Driver=MySQL"
CFG_SERVER = "127.0.0.1"
CFG_PORT = "3306"
CFG_DB = ""
CFG_USER = ""
CFG_PASS = ""

cfgZRaw = SiteYamlRaw()
If cfgZRaw <> "" Then
    cfgZSec = ""
    cfgZRows = Split(Replace(cfgZRaw, vbCr, ""), vbLf)
    For cfgZI = 0 To UBound(cfgZRows)
        cfgZRow = cfgZRows(cfgZI)
        ' 剥离 ASP 壳注释前缀（"' "），保留行首缩进（缩进区分段头与子键）
        If Left(cfgZRow, 2) = "' " Then
            cfgZRow = Mid(cfgZRow, 3)
        ElseIf cfgZRow = "'" Then
            cfgZRow = ""
        End If
        cfgZRow = RTrim(cfgZRow)
        If Trim(cfgZRow) <> "" And Left(Trim(cfgZRow), 1) <> "#" Then
            cfgZIndent = (Left(cfgZRow, 1) = " ")
            cfgZTrim2 = Trim(cfgZRow)
            cfgZPos = InStr(cfgZTrim2, ":")
            If cfgZPos > 0 Then
                cfgZKey = Trim(Left(cfgZTrim2, cfgZPos - 1))
                cfgZVal = Trim(Mid(cfgZTrim2, cfgZPos + 1))
                If Len(cfgZVal) >= 2 And Left(cfgZVal, 1) = """" And Right(cfgZVal, 1) = """" Then
                    cfgZVal = Mid(cfgZVal, 2, Len(cfgZVal) - 2)
                End If
                If cfgZVal = "" And Not cfgZIndent Then
                    ' 零缩进、无值键 → 段头（site: / database:）
                    cfgZSec = cfgZKey
                ElseIf cfgZIndent Then
                    Select Case cfgZSec & "." & cfgZKey
                        Case "database.driver"   : CFG_DRIVER = cfgZVal
                        Case "database.server"   : CFG_SERVER = cfgZVal
                        Case "database.port"     : CFG_PORT = cfgZVal
                        Case "database.name"     : CFG_DB = cfgZVal
                        Case "database.user"     : CFG_USER = cfgZVal
                        Case "database.password" : CFG_PASS = cfgZVal
                        Case "database.adodb"    : adodbMode = cfgZVal
                    End Select
                End If
            End If
        End If
    Next
End If

connReady = False
adodbMode = LCase(Trim(adodbMode & ""))
' 【键缺失/非法时兜底为 off，而非 eager】G3DB 移植完成后连接由引擎配置提供（G3DB.OpenFromEnv），
' yaml 里已不再保存 server/user/password 等参数 → 若此处仍兜底 eager，等于让一个没有连接串的
' ADODB 路径成为默认形态（打开会静默失败）。off 则是「明确不使用 ADODB」：任何触达回退分支的
' 调用都会由 AdodbOffStub 响亮报错，便于发现残留触点。
If adodbMode <> "off" And adodbMode <> "lazy" Then adodbMode = "off"
If adodbMode = "off" Then
    ' 【CONN_MODE Stage B2】off：ADODB 退役——conn 为响亮失败 stub；
    ' connReady=配置就绪（安装引导门据此放行，G3DB 承担实际访问）；
    ' EnsureConn/CloseConn 自动旁路。前置：B1 已清零全站未迁移 ADODB 触点
    ' 【10-10 修正】9e4fe36 把 database.* 移出 yaml（连接改由引擎配置 [g3db] 段 /
    ' MYSQL_* 环境变量承载，代码侧 G3DB.OpenFromEnv 建连）后，CFG_DB 恒为空，
    ' 旧判定 connReady=(CFG_DB<>"") 恒 False → loginsave/register/findpass 的
    ' 安装引导门全开，登录/自助注册/找回密码一律被踹到 install.asp（实测：
    ' 「一直跳安装锁提示」的真因，非数据库丢失）。off 模式下「配置就绪」的正确
    ' 含义 = 站点 yaml 存在且非空（DB 连通性属引擎配置职责，缺配置时由各页
    ' g3Ready=False 的既有降级语义呈现，不再误导到安装向导）
    connReady = (cfgZRaw <> "")
    Set conn = New AdodbOffStub
ElseIf adodbLazy = True Then
    ' 【CONN_MODE Stage A】lazy：页面 opt-in 后不在包含期建连——首次
    ' conn.Execute 前调 EnsureConn()，释放统一走 CloseConn()（connOpen 守卫）
    connOpen = False
Else
    ' eager（默认）：保持原行为——包含即打开，connReady=打开成功
    On Error Resume Next
    If CFG_DB <> "" Then
        Set conn = Server.CreateObject("ADODB.Connection")
        conn.ConnectionString = CFG_DRIVER & ";Server=" & CFG_SERVER & ";Port=" & CFG_PORT & _
            ";Database=" & CFG_DB & ";Uid=" & CFG_USER & ";Pwd=" & CFG_PASS & ";"
        conn.Open
        If Err.Number = 0 Then
            connReady = True
            connOpen = True
        End If
        Err.Clear
    End If
    On Error GoTo 0
End If
%>
