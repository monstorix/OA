Attribute VB_Name = "MigrateConfig"
Option Compare Database
Option Explicit

'=====================================================================
' MigrateConfig -- reads the toolkit's single INI configuration.
'
' WHY: paths, table names and column names used to be duplicated as
'      constants inside DataMigrate.bas / ExportOLE.bas /
'      ExportDocMeta.bas ("verify per copy" values that had to be kept
'      in sync by hand). Now they live in ONE file -- migrate.config.ini --
'      read by PowerShell and by these Access modules alike.
'
' HOW TO USE (from the other modules):
'      If Not CfgLoad(CFG_INI) Then ... put the INI where CFG_INI points ...
'      dir = CfgGet("ExportedFiles")
'      n   = CfgGetLong("MetaBatchRows")
'
' The ONLY setting left in each module is its CFG_INI constant (the path
' to this INI). migrate.cmd check compares it with the toolkit location.
'
' Keep this file PURE ASCII (Access imports .bas as system ANSI).
'=====================================================================

Private mDict As Object          ' Scripting.Dictionary: lowercased key -> value
Private mIniPath As String

' Load the INI (idempotent). Returns False when the file cannot be read.
Public Function CfgLoad(ByVal iniPath As String) As Boolean
    Dim st As ADODB.Stream
    Dim txt As String
    Dim rows As Variant
    Dim i As Long
    Dim row As String
    Dim eq As Long
    Dim k As String
    Dim v As String

    CfgLoad = False
    mIniPath = iniPath
    If mDict Is Nothing Then Set mDict = CreateObject("Scripting.Dictionary")
    mDict.RemoveAll

    ' UTF-8 read via ADODB.Stream (FSO OpenTextFile would mangle non-ASCII paths)
    On Error Resume Next
    Set st = New ADODB.Stream
    st.Type = adTypeText
    st.Charset = "utf-8"
    st.Open
    st.LoadFromFile iniPath
    If Err.Number <> 0 Then
        Err.Clear
        Set st = Nothing
        On Error GoTo 0
        Exit Function
    End If
    txt = st.ReadText
    st.Close
    Set st = Nothing
    On Error GoTo 0

    If Len(txt) > 0 And AscW(Left$(txt, 1)) = &HFEFF Then txt = Mid$(txt, 2)   ' tolerate BOM
    rows = Split(Replace(Replace(txt, vbCr, ""), Chr$(10) & Chr$(13), Chr$(10)), Chr$(10))
    For i = 0 To UBound(rows)
        row = Trim(rows(i))
        If Len(row) > 0 Then
            If Left$(row, 1) <> ";" And Left$(row, 1) <> "#" And Left$(row, 1) <> "[" Then
                eq = InStr(row, "=")
                If eq > 1 Then
                    k = LCase$(Trim(Left$(row, eq - 1)))
                    v = Trim(Mid$(row, eq + 1))
                    If Len(k) > 0 Then mDict(k) = v
                End If
            End If
        End If
    Next i
    CfgLoad = True
End Function

' String value; missing key returns "" (callers decide whether that is fatal)
Public Function CfgGet(ByVal key As String) As String
    Dim k As String
    CfgGet = ""
    If mDict Is Nothing Then Exit Function
    k = LCase$(Trim(key))
    If mDict.Exists(k) Then CfgGet = CStr(mDict(k))
End Function

' Long value; missing or non-numeric returns 0
Public Function CfgGetLong(ByVal key As String) As Long
    Dim s As String
    CfgGetLong = 0
    s = CfgGet(key)
    If Len(s) = 0 Then Exit Function
    If Not IsNumeric(s) Then Exit Function
    On Error Resume Next
    CfgGetLong = CLng(s)
    If Err.Number <> 0 Then
        Err.Clear
        CfgGetLong = 0
    End If
    On Error GoTo 0
End Function

' True when the INI was loaded and contains the key
Public Function CfgHas(ByVal key As String) As Boolean
    CfgHas = False
    If mDict Is Nothing Then Exit Function
    CfgHas = mDict.Exists(LCase$(Trim(key)))
End Function

' Clear, actionable message for a missing/unreadable INI
Public Function CfgMissingMsg(ByVal iniPath As String) As String
    CfgMissingMsg = "Configuration file not readable:" & vbCrLf & vbCrLf & _
        "  " & iniPath & vbCrLf & vbCrLf & _
        "Generate and download migrate.config.ini from the admin page" & vbCrLf & _
        "(Migration check-up -> Migration prep) and place it next to the" & vbCrLf & _
        "toolkit files. If you moved the toolkit, update CFG_INI in this" & vbCrLf & _
        "module and in the other two .bas modules accordingly."
End Function

' Convenience: load and verify a list of required keys.
' missingList returns a comma separated list of the missing ones.
Public Function CfgLoadChecked(ByVal iniPath As String, ByVal requiredKeys As String, ByRef missingList As String) As Boolean
    Dim keys As Variant
    Dim i As Long
    missingList = ""
    CfgLoadChecked = False
    If Not CfgLoad(iniPath) Then Exit Function
    keys = Split(requiredKeys, ",")
    For i = 0 To UBound(keys)
        If Not CfgHas(Trim(keys(i))) Then
            missingList = missingList & IIf(Len(missingList) > 0, ", ", "") & Trim(keys(i))
        End If
    Next i
    If Len(missingList) = 0 Then CfgLoadChecked = True
End Function
