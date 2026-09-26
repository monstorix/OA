<%
' platcfg.asp — 平台标签（标准 / 新媒）显示名与配色的共享读取
'
' 背景：平台标签不是标签表里的行，其显示名/配色存在 site_settings
' （tag_platform_{0,1}_{name,color}），归属由 doc.type 唯一决定。
' 此前只有 tags.asp 一处读取，稿件库/搜索列表把「标准/新媒 + is-info/is-warning」
' 硬编码在行渲染里 —— 管理端改了名称/配色，列表端毫无变化（同一样式两套口径）。
' 本 include 作为单一实现，供所有需要渲染平台徽章的页面包含（gjgl/search/tags）。
'
' 依赖（调用页须已具备）：conn.asp + g3conn.asp（g3/g3Ready/conn/adodbMode）
'                          与调用页自己的 TagColor()（色值白名单化）
' 失败语义：site_settings 缺失/查询失败一律静默返回默认值（标准/新媒 + 浅蓝/米黄），
'          绝不 500；不做 Session 缓存 —— 每次调用取最新值，管理端改名后立即生效
'          （调用页每页只调一次，开销为单条主键 IN 查询）
Function PlatCfg()
    Dim n0, c0, n1, c1, rsP, v, okP, sqlP
    n0 = "标准"
    c0 = "#D6EAF8"
    n1 = "新媒"
    c1 = "#FDEBD0"
    sqlP = "SELECT setting_key, setting_value FROM site_settings"
    sqlP = sqlP & " WHERE setting_key IN ('tag_platform_0_name','tag_platform_0_color'"
    sqlP = sqlP & ",'tag_platform_1_name','tag_platform_1_color')"
    okP = False
    On Error Resume Next
    Err.Clear
    Set rsP = Nothing
    If g3Ready Then
        Set rsP = g3.Query(sqlP)
        If Not IsEmpty(rsP) Then okP = True
    End If
    ' Not okP 前置判定：g3.Query 失败返回 Nothing 时 IsEmpty(Nothing)=False，不能只靠 IsEmpty
    If Not okP Then
        If adodbMode <> "off" Then
            Set rsP = conn.Execute(sqlP)
            If Err.Number = 0 Then okP = True
        End If
    End If
    If okP Then
        Do While Not rsP.EOF
            v = rsP("setting_value") & ""
            Select Case rsP("setting_key") & ""
                Case "tag_platform_0_name"
                    If Trim(v) <> "" Then n0 = Left(Trim(v), 20)
                Case "tag_platform_0_color"
                    c0 = TagColor(v)
                Case "tag_platform_1_name"
                    If Trim(v) <> "" Then n1 = Left(Trim(v), 20)
                Case "tag_platform_1_color"
                    c1 = TagColor(v)
            End Select
            rsP.MoveNext
        Loop
        rsP.Close
        Set rsP = Nothing
    End If
    Err.Clear
    On Error GoTo 0
    ' 返回 Array(标准名, 标准色, 新媒名, 新媒色)
    PlatCfg = Array(n0, c0, n1, c1)
End Function
%>