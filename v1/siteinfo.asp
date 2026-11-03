<%
' siteinfo.asp — 站点名称装载（固定解析模板，升级无需改写本文件）
' 配置唯一来源：config/site.yaml.asp（YAML 子集、ASP 壳护持）。
' SITE_NAME 用于：顶部导航品牌名（nav.asp）、登录页标题、注册/找回页等。
' 说明：包含 conn.asp 的页面中本文件随后被包含（如 register/findpass），
' SITE_NAME 只在此处 Dim 一次；未包含 conn 的公开页（login/notfound）亦可用。
Dim SITE_NAME
Dim cfgSRaw, cfgSSec, cfgSRows, cfgSRow, cfgSPos, cfgSKey, cfgSVal, cfgSI
Dim cfgSIndent, cfgSTrim2

' 读取 UTF-8 文本：【原生库迁移 G3Files】引擎原生 Read 优先（无 ADODB.Stream
' 的并发共享冲突问题），不可用或失败（返回空串）回退 Stream 三次即时重试
Function CfgSReadText(ByVal path)
    Dim st, attempt, g3f
    CfgSReadText = ""
    On Error Resume Next
    Err.Clear
    Set g3f = Server.CreateObject("G3Files")
    If Err.Number = 0 Then
        CfgSReadText = g3f.Read(path, "utf-8")
    End If
    Err.Clear
    On Error GoTo 0
    If CfgSReadText <> "" Then Exit Function
    For attempt = 1 To 3
        On Error Resume Next
        Err.Clear
        Set st = Server.CreateObject("ADODB.Stream")
        st.Type = 2
        st.Charset = "utf-8"
        st.Open
        st.LoadFromFile path
        If Err.Number = 0 Then CfgSReadText = st.ReadText
        st.Close
        Set st = Nothing
        On Error GoTo 0
        If CfgSReadText <> "" Then Exit Function
    Next
End Function

' 原始 yaml 文本获取（Application 缓存 + mtime 版本戳）：与 conn.asp 的
' SiteYamlRaw 同口径镜像（本文件亦被未含 conn 的公开页独立包含，故自持
' 一份；两者共用同一组 Application 键，先到者读盘、后到者命中缓存）。
' 并发安全同 conn.asp：常态只读；读盘在锁外；写入持 Application.Lock
' 并双检，避免共享 map 的无锁写竞态（生产 concurrent map fatal 整改）
Function CfgSYamlRaw()
    Dim fso, f, ver, fresh
    CfgSYamlRaw = Application("site_yaml_raw") & ""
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
        Exit Function
    End If
    On Error GoTo 0
    If ver = Application("site_yaml_ver") & "" Then Exit Function  ' 命中缓存
    fresh = CfgSReadText(Server.MapPath("config/site.yaml.asp"))
    If fresh = "" Then Exit Function    ' 重读失败：沿用缓存
    Application.Lock
    If Application("site_yaml_ver") & "" <> ver Then
        Application("site_yaml_raw") = fresh
        Application("site_yaml_ver") = ver
    End If
    Application.Unlock
    CfgSYamlRaw = Application("site_yaml_raw") & ""
End Function

' 缺省兜底（yaml 缺失/损坏时使用，页面不 500）
SITE_NAME = "融媒体稿件系统"

cfgSRaw = CfgSYamlRaw()
If cfgSRaw <> "" Then
    cfgSSec = ""
    cfgSRows = Split(Replace(cfgSRaw, vbCr, ""), vbLf)
    For cfgSI = 0 To UBound(cfgSRows)
        cfgSRow = cfgSRows(cfgSI)
        ' 剥离 ASP 壳注释前缀（"' "），保留行首缩进（缩进区分段头与子键）
        If Left(cfgSRow, 2) = "' " Then
            cfgSRow = Mid(cfgSRow, 3)
        ElseIf cfgSRow = "'" Then
            cfgSRow = ""
        End If
        cfgSRow = RTrim(cfgSRow)
        If Trim(cfgSRow) <> "" And Left(Trim(cfgSRow), 1) <> "#" Then
            cfgSIndent = (Left(cfgSRow, 1) = " ")
            cfgSTrim2 = Trim(cfgSRow)
            cfgSPos = InStr(cfgSTrim2, ":")
            If cfgSPos > 0 Then
                cfgSKey = Trim(Left(cfgSTrim2, cfgSPos - 1))
                cfgSVal = Trim(Mid(cfgSTrim2, cfgSPos + 1))
                If Len(cfgSVal) >= 2 And Left(cfgSVal, 1) = """" And Right(cfgSVal, 1) = """" Then
                    cfgSVal = Mid(cfgSVal, 2, Len(cfgSVal) - 2)
                End If
                If cfgSVal = "" And Not cfgSIndent Then
                    ' 零缩进、无值键 → 段头（site: / database:）
                    cfgSSec = cfgSKey
                ElseIf cfgSIndent And cfgSSec = "site" And cfgSKey = "name" Then
                    ' 仅取 site 段的 name（database 段同名键不受影响）
                    If cfgSVal <> "" Then SITE_NAME = cfgSVal
                End If
            End If
        End If
    Next
End If
%>
