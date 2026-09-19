<%
' siteinfo.asp — 站点名称装载（固定解析模板，升级无需改写本文件）
' 配置唯一来源：config/site.yaml.asp（YAML 子集、ASP 壳护持）。
' SITE_NAME 用于：顶部导航品牌名（nav.asp）、登录页标题、注册/找回页等。
' 说明：包含 conn.asp 的页面中本文件随后被包含（如 register/findpass），
' SITE_NAME 只在此处 Dim 一次；未包含 conn 的公开页（login/notfound）亦可用。
Dim SITE_NAME
Dim cfgSRaw, cfgSSec, cfgSRows, cfgSRow, cfgSPos, cfgSKey, cfgSVal, cfgSI
Dim cfgSIndent, cfgSTrim2

' 缺省兜底（yaml 缺失/损坏时使用，页面不 500）
SITE_NAME = "融媒体稿件系统"

Function CfgSReadText(ByVal path)
    Dim st
    CfgSReadText = ""
    On Error Resume Next
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.LoadFromFile path
    CfgSReadText = st.ReadText
    st.Close
    Set st = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        CfgSReadText = ""
    End If
    On Error GoTo 0
End Function

cfgSRaw = CfgSReadText(Server.MapPath("config/site.yaml.asp"))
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
