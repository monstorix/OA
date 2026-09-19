<%
Option Explicit
' conn.asp — 数据库连接与配置装载（固定解析模板，升级无需改写本文件）
' 配置唯一来源：config/site.yaml.asp（YAML 子集、ASP 壳护持，防口令泄露）。
' 职责：解析配置 → 打开数据库连接 → 声明 pageTitle（满足页面级 Option
' Explicit）。站点名称 SITE_NAME 由 siteinfo.asp 装载（本页不涉及）。
' 数据库迁移（Linux/AxonASP）仅需调整 yaml 中 database.driver 前缀。
Dim conn, connReady
Dim pageTitle
Dim CFG_DRIVER, CFG_SERVER, CFG_PORT, CFG_DB, CFG_USER, CFG_PASS
Dim cfgZRaw, cfgZSec, cfgZRows, cfgZRow, cfgZPos, cfgZKey, cfgZVal, cfgZI
Dim cfgZIndent, cfgZTrim2

' 读取 UTF-8 文本（ADODB.Stream；FSO 不支持 UTF-8）
Function CfgReadText(ByVal path)
    Dim st
    CfgReadText = ""
    On Error Resume Next
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.LoadFromFile path
    CfgReadText = st.ReadText
    st.Close
    Set st = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        CfgReadText = ""
    End If
    On Error GoTo 0
End Function

' 缺省兜底（yaml 缺失/损坏时：connReady=False 引导安装向导，页面不 500）
CFG_DRIVER = "Driver=MySQL"
CFG_SERVER = "127.0.0.1"
CFG_PORT = "3306"
CFG_DB = ""
CFG_USER = ""
CFG_PASS = ""

cfgZRaw = CfgReadText(Server.MapPath("config/site.yaml.asp"))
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
                    End Select
                End If
            End If
        End If
    Next
End If

connReady = False
On Error Resume Next
If CFG_DB <> "" Then
    Set conn = Server.CreateObject("ADODB.Connection")
    conn.ConnectionString = CFG_DRIVER & ";Server=" & CFG_SERVER & ";Port=" & CFG_PORT & _
        ";Database=" & CFG_DB & ";Uid=" & CFG_USER & ";Pwd=" & CFG_PASS & ";"
    conn.Open
    If Err.Number = 0 Then connReady = True
    Err.Clear
End If
On Error GoTo 0
%>
