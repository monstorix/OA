Attribute VB_Name = "ExportDocMeta"
Option Compare Database
Option Explicit

'=====================================================================
' ExportDocMeta -- Step 3 of the migration pipeline (see migrate/README.md)
'
' WHAT: exports the METADATA columns of the legacy Doc table into a MySQL
'       import script for the staging table doc_old.
'
' WHY : the body text (DocContent) is merged back by Convert-DocToHtml.ps1
'       in "-MergeOnly" mode, which only UPDATEs rows that ALREADY exist in
'       the target table. This module fills that gap: it inserts
'       id/DocTitle/DocData/gjdata/Reporter/modder/modtime/status/type and
'       deliberately never touches DocContent.
'
' OUTPUT:
'   1) CFG_OUT_SQL    INSERT ... ON DUPLICATE KEY UPDATE (idempotent, safe to re-run)
'   2) CFG_OUT_REPORT row count / NULL counts / source db / timings
'                     -- read by migrate.cmd for automatic reconciliation
'
' PREREQ: run DataMigrate.bas first (Reporter/modder/status must be filled).
' RUN   : Access -> Alt+F11 -> this module -> run the ExportDocMeta procedure.
'
' NOTE: keep this file PURE ASCII. Access imports .bas as system ANSI,
'       so UTF-8 Chinese in comments/messages would be garbled.
'=====================================================================

'----------------------- Config (single source: migrate.config.ini) -----------
' Paths / table names come from migrate.config.ini via MigrateConfig.bas; only
' CFG_INI is kept here (migrate.cmd check compares it with the toolkit location).
Private Const CFG_INI As String = "D:\Migrate\toolkit\migrate.config.ini"

Private CFG_OUT_SQL As String
Private CFG_OUT_REPORT As String
Private CFG_TABLE_DOC As String
Private CFG_TARGET_TABLE As String
Private CFG_ID_COL As String
Private CFG_BATCH_ROWS As Long

Private Function LoadCfg() As Boolean
    Dim missing As String
    LoadCfg = False
    If Not CfgLoadChecked(CFG_INI, "MetaSql,MetaReport,DocTable,TargetTable,DocIdCol", missing) Then
        MsgBox CfgMissingMsg(CFG_INI) & vbCrLf & vbCrLf & _
               "Required keys: MetaSql, MetaReport, DocTable, TargetTable, DocIdCol" & _
               IIf(Len(missing) > 0, vbCrLf & "Missing: " & missing, ""), vbCritical, "ExportDocMeta"
        Exit Function
    End If
    CFG_OUT_SQL = CfgGet("MetaSql")
    CFG_OUT_REPORT = CfgGet("MetaReport")
    CFG_TABLE_DOC = CfgGet("DocTable")
    CFG_TARGET_TABLE = CfgGet("TargetTable")
    CFG_ID_COL = CfgGet("DocIdCol")
    CFG_BATCH_ROWS = CfgGetLong("MetaBatchRows")
    If CFG_BATCH_ROWS < 1 Then CFG_BATCH_ROWS = 200
    LoadCfg = True
End Function
'------------------------------------------------------------------------------

' Metadata spec: source column, target column, type (S=text D=date N=number)
' Missing source columns are skipped and listed in the report.
' Rename entries here when a legacy copy uses different column names.
Private Function MetaSpecs() As Variant
    MetaSpecs = Array( _
        "DocTitle", "DocTitle", "S", _
        "DocData", "DocData", "D", _
        "gjdata", "gjdata", "D", _
        "Reporter", "Reporter", "N", _
        "modder", "modder", "N", _
        "modtime", "modtime", "D", _
        "status", "status", "N", _
        "type", "type", "N")
End Function

Public Sub ExportDocMeta()
    If Not LoadCfg() Then Exit Sub
    Dim conn As ADODB.Connection
    Dim rs As ADODB.Recordset
    Dim st As ADODB.Stream
    Dim fso As Object
    Dim specs As Variant
    Dim hasCol() As Boolean
    Dim nullCnt() As Long
    Dim i As Long, nSpec As Long, nRows As Long
    Dim srcCols As String, tgtCols As String, updList As String
    Dim skipCols As String, nullTxt As String, vals As String
    Dim colSrc As String, colTgt As String, colType As String
    Dim idOk As Boolean
    Dim t0 As Single, t1 As Single
    Dim srcName As String, startedAt As String
    Dim f As ADODB.Field

    ' ---- open the source database ----
    Set conn = CurrentProject.Connection
    srcName = CurrentDb.Name
    startedAt = Format$(Now, "yyyy-mm-dd hh:nn:ss")

    specs = MetaSpecs()
    nSpec = (UBound(specs) + 1) \ 3
    ReDim hasCol(0 To nSpec - 1)
    ReDim nullCnt(0 To nSpec - 1)

    ' ---- probe the source table once (no per-row column lookups) ----
    On Error Resume Next
    Set rs = New ADODB.Recordset
    rs.Open "SELECT * FROM [" & CFG_TABLE_DOC & "]", conn, adOpenForwardOnly, adLockReadOnly, adCmdText
    If Err.Number <> 0 Then
        MsgBox "Cannot open source table [" & CFG_TABLE_DOC & "]:" & vbCrLf & Err.Description & vbCrLf & vbCrLf & _
               "Check requirements in migrate.config.ini (key: DocTable / DocIdCol).", vbCritical, "ExportDocMeta"
        Err.Clear
        On Error GoTo 0
        Exit Sub
    End If
    On Error GoTo 0

    idOk = False
    For Each f In rs.Fields
        If StrComp(f.Name, CFG_ID_COL, vbTextCompare) = 0 Then idOk = True
    Next f
    If Not idOk Then
        MsgBox "Primary key column [" & CFG_ID_COL & "] not found in [" & CFG_TABLE_DOC & "]." & vbCrLf & _
               "Check requirements in migrate.config.ini (key: DocIdCol).", vbCritical, "ExportDocMeta"
        rs.Close
        Set rs = Nothing
        Exit Sub
    End If

    srcCols = "[" & CFG_ID_COL & "]"
    tgtCols = "`" & CFG_ID_COL & "`"
    updList = ""
    skipCols = ""
    For i = 0 To nSpec - 1
        colSrc = CStr(specs(i * 3))
        colTgt = CStr(specs(i * 3 + 1))
        hasCol(i) = FieldExists(rs, colSrc)
        If hasCol(i) Then
            srcCols = srcCols & ", [" & colSrc & "]"
            tgtCols = tgtCols & ", `" & colTgt & "`"
            updList = updList & IIf(Len(updList) > 0, ", ", "") & _
                      "`" & colTgt & "`=VALUES(`" & colTgt & "`)"
        Else
            skipCols = skipCols & IIf(Len(skipCols) > 0, ", ", "") & colSrc
        End If
    Next i

    ' ---- reopen with only the needed columns (never pull DocContent) ----
    rs.Close
    rs.Open "SELECT " & srcCols & " FROM [" & CFG_TABLE_DOC & "]", conn, _
            adOpenForwardOnly, adLockReadOnly, adCmdText

    ' ---- output SQL (UTF-8 without BOM) ----
    Set fso = CreateObject("Scripting.FileSystemObject")
    EnsureDir fso, ParentDir(CFG_OUT_SQL)
    EnsureDir fso, ParentDir(CFG_OUT_REPORT)
    Set st = New ADODB.Stream
    st.Type = adTypeText
    st.Charset = "utf-8"
    st.Open
    st.WriteText "SET NAMES utf8mb4;" & vbCrLf

    t0 = Timer
    Do While Not rs.EOF
        nRows = nRows + 1
        vals = SqlNum(rs.Fields(CFG_ID_COL).Value)
        For i = 0 To nSpec - 1
            If hasCol(i) Then
                colSrc = CStr(specs(i * 3))
                colType = UCase$(CStr(specs(i * 3 + 2)))
                If IsNull(rs.Fields(colSrc).Value) Then nullCnt(i) = nullCnt(i) + 1
                Select Case colType
                    Case "S": vals = vals & ", " & SqlStr(Nz(rs.Fields(colSrc).Value, ""))
                    Case "D": vals = vals & ", " & SqlDate(rs.Fields(colSrc).Value)
                    Case Else: vals = vals & ", " & SqlNum(rs.Fields(colSrc).Value)
                End Select
            End If
        Next i

        If (nRows Mod CFG_BATCH_ROWS) = 1 Then st.WriteText "START TRANSACTION;" & vbCrLf
        st.WriteText "INSERT INTO " & CFG_TARGET_TABLE & " (" & tgtCols & ") VALUES (" & vals & ")" & _
                     " ON DUPLICATE KEY UPDATE " & updList & ";" & vbCrLf
        If (nRows Mod CFG_BATCH_ROWS) = 0 Then st.WriteText "COMMIT;" & vbCrLf
        rs.MoveNext
    Loop
    If (nRows Mod CFG_BATCH_ROWS) <> 0 Then st.WriteText "COMMIT;" & vbCrLf
    t1 = Timer

    rs.Close
    Set rs = Nothing
    Set conn = Nothing
    st.SaveToFile CFG_OUT_SQL, adSaveCreateOverWrite
    st.Close
    Set st = Nothing

    ' ---- report (consumed by migrate.cmd) ----
    nullTxt = ""
    For i = 0 To nSpec - 1
        If nullCnt(i) > 0 Then
            nullTxt = nullTxt & IIf(Len(nullTxt) > 0, ", ", "") & CStr(specs(i * 3)) & "=" & nullCnt(i)
        End If
    Next i

    Set st = New ADODB.Stream
    st.Type = adTypeText
    st.Charset = "utf-8"
    st.Open
    st.WriteText "ExportDocMeta report" & vbCrLf
    st.WriteText "Source        : " & srcName & vbCrLf
    st.WriteText "Rows          : " & nRows & vbCrLf
    st.WriteText "Started       : " & startedAt & vbCrLf
    st.WriteText "Finished      : " & Format$(Now, "yyyy-mm-dd hh:nn:ss") & vbCrLf
    st.WriteText "ElapsedSec    : " & Format$(t1 - t0, "0.0") & vbCrLf
    st.WriteText "TargetTable   : " & CFG_TARGET_TABLE & vbCrLf
    st.WriteText "ColumnsUsed   : " & Replace(tgtCols, "`", "") & vbCrLf
    st.WriteText "ColumnsSkipped: " & IIf(Len(skipCols) = 0, "(none)", skipCols) & vbCrLf
    st.WriteText "NullCounts    : " & IIf(Len(nullTxt) = 0, "(none)", nullTxt) & vbCrLf
    st.WriteText "OutSql        : " & CFG_OUT_SQL & vbCrLf
    st.WriteText "Note          : DocContent is NOT exported here; Convert-DocToHtml.ps1 merges it back." & vbCrLf
    st.SaveToFile CFG_OUT_REPORT, adSaveCreateOverWrite
    st.Close
    Set st = Nothing
    Set fso = Nothing

    MsgBox "Metadata export finished." & vbCrLf & vbCrLf & _
           "Rows : " & nRows & vbCrLf & _
           "SQL  : " & CFG_OUT_SQL & vbCrLf & _
           "Rpt  : " & CFG_OUT_REPORT & vbCrLf & _
           IIf(Len(skipCols) > 0, vbCrLf & "Skipped columns (absent in legacy db, normal): " & skipCols & vbCrLf, "") & _
           vbCrLf & "Next: run  migrate.cmd meta", vbInformation, "ExportDocMeta"
End Sub

'=====================================================================
' Helpers
'=====================================================================

' Text literal: escape backslash, quote, control chars and newlines
' (same rules as ConvertTo-MysqlLiteral in Convert-DocToHtml.ps1).
Private Function SqlStr(ByVal s As String) As String
    Dim x As String
    x = Replace(s, "\", "\\")
    x = Replace(x, "'", "\'")
    x = Replace(x, Chr$(0), "\0")
    x = Replace(x, Chr$(26), "\Z")
    x = Replace(x, vbCrLf, "\n")
    x = Replace(x, vbLf, "\n")
    x = Replace(x, vbCr, "\n")
    SqlStr = "'" & x & "'"
End Function

' Number literal: NULL when empty / not numeric / overflow.
Private Function SqlNum(ByVal v As Variant) As String
    If IsNull(v) Or IsEmpty(v) Then
        SqlNum = "NULL"
        Exit Function
    End If
    If Not IsNumeric(v) Then
        SqlNum = "NULL"
        Exit Function
    End If
    On Error Resume Next
    SqlNum = CStr(CLng(v))
    If Err.Number <> 0 Then
        Err.Clear
        SqlNum = "NULL"
    End If
    On Error GoTo 0
End Function

' Date literal: NULL when empty / invalid, else 'YYYY-MM-DD HH:NN:SS'.
Private Function SqlDate(ByVal v As Variant) As String
    If IsNull(v) Or IsEmpty(v) Then
        SqlDate = "NULL"
        Exit Function
    End If
    If Not IsDate(v) Then
        SqlDate = "NULL"
        Exit Function
    End If
    SqlDate = "'" & Format$(v, "yyyy-mm-dd hh:nn:ss") & "'"
End Function

' True when the recordset exposes a field with this name (case-insensitive).
Private Function FieldExists(rs As ADODB.Recordset, ByVal name As String) As Boolean
    Dim f As ADODB.Field
    FieldExists = False
    For Each f In rs.Fields
        If StrComp(f.Name, name, vbTextCompare) = 0 Then
            FieldExists = True
            Exit Function
        End If
    Next f
End Function

' Parent directory of a path, including the trailing backslash.
Private Function ParentDir(ByVal p As String) As String
    Dim k As Long
    k = InStrRev(p, "\")
    If k > 0 Then ParentDir = Left$(p, k) Else ParentDir = ""
End Function

' Create the directory when missing.
Private Sub EnsureDir(ByVal fso As Object, ByVal dirPath As String)
    If Len(dirPath) = 0 Then Exit Sub
    If Not fso.FolderExists(dirPath) Then fso.CreateFolder dirPath
End Sub
