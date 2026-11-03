Attribute VB_Name = "DataMigrate"
Option Compare Database
Option Explicit

'=====================================================================
' Doc table - transitional data migration (ADODB, pure ASCII)
' Build 4 - fixes "ByRef argument type mismatch" (compile error)
'
' Root cause: bare-name calls such as Split() can be SHADOWED by
' legacy UDFs living in old replica databases (VBA had no built-in
' Split() before Access 2000, so old tool modules ship their own).
' Such UDFs typically declare ByRef ... As String parameters, so a
' Variant array element passed into them is rejected at compile time
' as "ByRef argument type mismatch".
'
' Fix strategy:
'   1. EnsureLogColumns rewritten: spec strings parsed with
'      InStr/Left$/Mid$ into typed String locals. No Split(),
'      no Variant pass-through into String parameters.
'   2. Every INPUT parameter is now ByVal module-wide; only true
'      out-parameters remain ByRef. ByVal accepts anything.
'   3. SplitNameParts uses a hand-written tokenizer instead of
'      bare Split(), protecting the per-row loop as well.
'
' Reference: Microsoft ActiveX Data Objects 2.x / 6.x Library
'
' [MIGRATION TOOLKIT] Step 1 of 5 -- see migrate/README.md
' Order: (1) this module -> (2) ExportOLE.bas -> (3) ExportDocMeta.bas
'        -> (4) migrate.cmd meta  -> (5) migrate.cmd convert
' WARNING: this module MODIFIES the legacy database (adds Reporter/modder/status
'          to Doc and writes tbl_MigrationLog). Run it on a COPY: duplicate the
'          whole .mdb first and keep the original untouched as evidence.
' Table/column names now come from migrate.config.ini (single source, read via
' MigrateConfig.bas) -- nothing to keep in sync by hand for each legacy copy.
' migrate.cmd check compares the CFG_INI path below with the toolkit location.
'=====================================================================

'---------------- Config -----------------------------------------------------
' Single source of truth: migrate.config.ini (read via MigrateConfig.bas).
' Only the path to that INI is kept here; everything else is read from it.
Private Const CFG_INI As String = "D:\Migrate\toolkit\migrate.config.ini"

Private TBL_DOC As String
Private TBL_USER As String
Private FLD_DOC_ID As String
Private FLD_USER_ID As String
Private FLD_USER_NAME As String

' This module's own bookkeeping, unrelated to the site schema
Private Const TBL_LOG As String = "tbl_MigrationLog"
Private Const USER_FILTER As String = ""
Private Const CONFIRM_BEFORE_RUN As Boolean = True

Private Function LoadCfg() As Boolean
    Dim missing As String
    LoadCfg = False
    If Not CfgLoadChecked(CFG_INI, "DocTable,UserTable,DocIdCol,UserIdCol,UserNameCol", missing) Then
        MsgBox CfgMissingMsg(CFG_INI) & vbCrLf & vbCrLf & _
               "Required keys: DocTable, UserTable, DocIdCol, UserIdCol, UserNameCol" & _
               IIf(Len(missing) > 0, vbCrLf & "Missing: " & missing, ""), vbCritical, "DataMigrate"
        Exit Function
    End If
    TBL_DOC = CfgGet("DocTable")
    TBL_USER = CfgGet("UserTable")
    FLD_DOC_ID = CfgGet("DocIdCol")
    FLD_USER_ID = CfgGet("UserIdCol")
    FLD_USER_NAME = CfgGet("UserNameCol")
    LoadCfg = True
End Function
'------------------------------------------------------------------------------

' Field names actually resolved for THIS database copy
Private mDocID As String, mJzmz As String, mZprmz As String
Private mZprsp As String, mZpsfbtg As String
Private mReporter As String, mModder As String, mStatus As String
Private mUserID As String, mUserName As String

Private m_UserDict As Object
Private m_DupDict As Object
Private mLastSQL As String
Private mRemap As String

'--------------------------- Main routine ----------------------------
Public Sub Migrate_Doc_TransitionalData()
    If Not LoadCfg() Then Exit Sub
    Dim conn As ADODB.Connection, rs As ADODB.Recordset
    Dim total As Long, okRep As Long, missRep As Long
    Dim okMod As Long, missMod As Long
    Dim cntStatus(0 To 2) As Long, invalidCombo As Long
    Dim docID As Variant, v As Variant, stv As Long
    Dim ms As Long, note As String, invalid As Boolean
    Dim inTrans As Boolean, msg As String, pf As String, remapNote As String

    On Error GoTo ErrHandler
    Set conn = CurrentProject.Connection

    If CONFIRM_BEFORE_RUN Then
        If MsgBox("About to write transitional fields Reporter / modder / status " & _
                  "into table [" & TBL_DOC & "]." & vbCrLf & _
                  "Make sure this database copy has been backed up. Continue?", _
                  vbYesNo + vbExclamation, "Transitional Data Migration") = vbNo Then Exit Sub
    End If

    ' 0. Log table first (independent), then schema preflight.
    EnsureLogTable conn
    pf = PreflightCheck(conn, remapNote)
    If Len(pf) > 0 Then
        Debug.Print pf
        MsgBox "Migration ABORTED: schema preflight failed." & vbCrLf & vbCrLf & _
               Left$(pf, 800) & IIf(Len(pf) > 800, vbCrLf & _
               "... (full report in Immediate window, Ctrl+G)", "") & vbCrLf & vbCrLf & _
               "Run Report_Schema to list actual table/field names of this copy, " & _
               "then fix the configuration constants at the top of the module.", _
               vbCritical, "Schema Mismatch"
        Exit Sub
    End If
    If Len(remapNote) > 0 Then Debug.Print "Auto-remapped:" & vbCrLf & remapNote

    ' 1. User dictionary
    BuildUserDict conn

    ' 2. Row-by-row update inside one transaction
    conn.BeginTrans
    inTrans = True

    mLastSQL = "SELECT [" & mDocID & "],[" & mJzmz & "],[" & mZprmz & "],[" & mZprsp & _
               "],[" & mZpsfbtg & "],[" & mReporter & "],[" & mModder & "],[" & mStatus & _
               "] FROM [" & TBL_DOC & "]"
    Set rs = New ADODB.Recordset
    rs.Open mLastSQL, conn, adOpenKeyset, adLockOptimistic, adCmdText

    Do Until rs.EOF
        total = total + 1
        docID = rs.Fields(mDocID).Value

        '------ (1) Reporter ------
        v = ResolveUser(rs.Fields(mJzmz).Value, ms, note)
        Select Case ms
            Case 1
                rs.Fields(mReporter).Value = v
                okRep = okRep + 1
                If Len(note) > 0 Then WriteLog conn, docID, "Reporter", _
                    Nz(rs.Fields(mJzmz).Value, ""), "Matched (" & note & ")"
            Case -1
                rs.Fields(mReporter).Value = Null
                missRep = missRep + 1
                WriteLog conn, docID, "Reporter", _
                    Nz(rs.Fields(mJzmz).Value, ""), "No match in oauser, set to NULL"
            Case 0
        End Select

        '------ (2) modder ------
        v = ResolveUser(rs.Fields(mZprmz).Value, ms, note)
        Select Case ms
            Case 1
                rs.Fields(mModder).Value = v
                okMod = okMod + 1
                If Len(note) > 0 Then WriteLog conn, docID, "modder", _
                    Nz(rs.Fields(mZprmz).Value, ""), "Matched (" & note & ")"
            Case -1
                rs.Fields(mModder).Value = Null
                missMod = missMod + 1
                WriteLog conn, docID, "modder", _
                    Nz(rs.Fields(mZprmz).Value, ""), "No match in oauser, set to NULL"
            Case 0
        End Select

        '------ (3) status ------
        invalid = False
        stv = MapStatus(rs.Fields(mZprsp).Value, rs.Fields(mZpsfbtg).Value, invalid)
        rs.Fields(mStatus).Value = stv
        cntStatus(stv) = cntStatus(stv) + 1
        If invalid Then
            invalidCombo = invalidCombo + 1
            WriteLog conn, docID, "status", "zprsp=No, zpsfbtg=Yes", _
                     "Contradiction (rejected but not reviewed), treated as 0"
        End If

        rs.Update
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing

    conn.CommitTrans
    inTrans = False

    msg = "Migration finished." & vbCrLf & vbCrLf & _
          "Total records: " & total & vbCrLf & _
          "Reporter matched: " & okRep & ", not matched: " & missRep & vbCrLf & _
          "modder   matched: " & okMod & ", not matched: " & missMod & vbCrLf & _
          "status pending(0): " & cntStatus(0) & ", approved(1): " & cntStatus(1) & _
          ", rejected(2): " & cntStatus(2) & vbCrLf & _
          "Contradictory approval records: " & invalidCombo
    If Len(remapNote) > 0 Then msg = msg & vbCrLf & vbCrLf & "Auto-remapped fields:" & vbCrLf & remapNote
    msg = msg & vbCrLf & vbCrLf & "Details in log table [" & TBL_LOG & "]."
    Debug.Print msg
    MsgBox msg, vbInformation, "Migration Result"
    Exit Sub

ErrHandler:
    If inTrans Then conn.RollbackTrans
    If Err.Number = -2147217904 Then   ' 0x80040E10
        DiagnoseParamError conn, mLastSQL
        MsgBox "Error 0x80040E10: a field name used in SQL was not found in this " & _
               "database copy, so Jet treated it as an unbound parameter." & vbCrLf & vbCrLf & _
               "Offending identifiers (if the provider exposes them) were printed to " & _
               "the Immediate window (Ctrl+G)." & vbCrLf & _
               "Run Report_Schema, compare with the configuration constants, fix them, " & _
               "then run the migration again.", vbCritical, "Schema Mismatch"
    Else
        MsgBox "Migration failed, all changes rolled back." & vbCrLf & _
               "Error " & Err.Number & ": " & Err.Description, vbCritical, "Error"
    End If
End Sub

'===================== Schema preflight =====================
Private Function PreflightCheck(ByVal conn As ADODB.Connection, _
                                ByRef remapNote As String) As String
    Dim missing As String
    mRemap = ""

    ' --- Doc table ---
    If Not TableExists(conn, TBL_DOC) Then
        PreflightCheck = "Table [" & TBL_DOC & "] NOT FOUND in this database copy." & _
                         vbCrLf & ListTableNames(conn)
        Exit Function
    End If
    missing = missing & ResolveRequired(conn, TBL_DOC, FLD_DOC_ID, mDocID)
    missing = missing & ResolveRequired(conn, TBL_DOC, "jzmz", mJzmz)
    missing = missing & ResolveRequired(conn, TBL_DOC, "zprmz", mZprmz)
    missing = missing & ResolveRequired(conn, TBL_DOC, "zprsp", mZprsp)
    missing = missing & ResolveRequired(conn, TBL_DOC, "zpsfbtg", mZpsfbtg)

    ' transitional fields: create them, then verify they really exist
    EnsureDocFields conn
    missing = missing & ResolveRequired(conn, TBL_DOC, "Reporter", mReporter)
    missing = missing & ResolveRequired(conn, TBL_DOC, "modder", mModder)
    missing = missing & ResolveRequired(conn, TBL_DOC, "status", mStatus)

    ' --- oauser table ---
    If Not TableExists(conn, TBL_USER) Then
        missing = missing & "Table [" & TBL_USER & "] NOT FOUND" & vbCrLf & ListTableNames(conn)
    Else
        missing = missing & ResolveRequired(conn, TBL_USER, FLD_USER_ID, mUserID)
        missing = missing & ResolveRequired(conn, TBL_USER, FLD_USER_NAME, mUserName)
    End If

    remapNote = mRemap
    If Len(missing) > 0 Then
        PreflightCheck = "Fields required by the module but NOT found in this copy:" & _
                         vbCrLf & missing & vbCrLf & vbCrLf & _
                         ListColumns(conn, TBL_DOC) & vbCrLf & ListColumns(conn, TBL_USER)
    End If
End Function

' Returns "" on success; a report line on failure. Fills actualOut.
Private Function ResolveRequired(ByVal conn As ADODB.Connection, _
                                 ByVal table As String, ByVal wanted As String, _
                                 ByRef actualOut As String) As String
    Dim d As Object, actual As String
    Set d = ColumnMap(conn, table)
    If FindColumn(d, wanted, actual) Then
        actualOut = actual
        If StrComp(actual, wanted, vbBinaryCompare) <> 0 Then
            mRemap = mRemap & "  [" & table & "] " & wanted & " -> [" & actual & "]" & vbCrLf
        End If
        ResolveRequired = ""
    Else
        actualOut = wanted
        ResolveRequired = "  [" & table & "] field [" & wanted & "] NOT FOUND" & vbCrLf
    End If
End Function

' normalized-name -> actual-name dictionary for one table
Private Function ColumnMap(ByVal conn As ADODB.Connection, _
                           ByVal table As String) As Object
    Dim rs As ADODB.Recordset, d As Object, cn As String
    Set d = CreateObject("Scripting.Dictionary")
    d.CompareMode = vbTextCompare
    Set rs = conn.OpenSchema(adSchemaColumns, Array(Empty, Empty, table))
    Do Until rs.EOF
        cn = Nz(rs.Fields("COLUMN_NAME").Value, "")
        If Len(cn) > 0 Then
            If Not d.Exists(NormIdent(cn)) Then d.Add NormIdent(cn), cn
        End If
        rs.MoveNext
    Loop
    rs.Close
    Set ColumnMap = d
End Function

Private Function FindColumn(ByVal d As Object, ByVal wanted As String, _
                            ByRef actual As String) As Boolean
    Dim k As Variant
    For Each k In d.Keys            ' exact match first (case-insensitive)
        If StrComp(d(k), wanted, vbTextCompare) = 0 Then
            actual = d(k): FindColumn = True: Exit Function
        End If
    Next k
    If d.Exists(NormIdent(wanted)) Then   ' normalized fallback
        actual = d(NormIdent(wanted)): FindColumn = True
    End If
End Function

Private Function NormIdent(ByVal s As String) As String
    Dim t As String
    t = LCase$(Trim$(s))
    t = Replace(t, " ", "")
    t = Replace(t, ChrW(&H3000), "")      ' ideographic space
    On Error Resume Next
    t = StrConv(t, vbNarrow)              ' full-width -> half-width where applicable
    On Error GoTo 0
    NormIdent = t
End Function

Private Function TableExists(ByVal conn As ADODB.Connection, _
                             ByVal table As String) As Boolean
    Dim rs As ADODB.Recordset
    Set rs = conn.OpenSchema(adSchemaTables)
    Do Until rs.EOF
        If StrComp(rs.Fields("TABLE_NAME").Value, table, vbTextCompare) = 0 Then
            If InStr(1, rs.Fields("TABLE_TYPE").Value & "", "SYSTEM", vbTextCompare) = 0 Then
                TableExists = True: Exit Do
            End If
        End If
        rs.MoveNext
    Loop
    rs.Close
End Function

Private Function ListTableNames(ByVal conn As ADODB.Connection) As String
    Dim rs As ADODB.Recordset, s As String
    Set rs = conn.OpenSchema(adSchemaTables)
    Do Until rs.EOF
        If InStr(1, rs.Fields("TABLE_TYPE").Value & "", "SYSTEM", vbTextCompare) = 0 Then
            s = s & "[" & rs.Fields("TABLE_NAME").Value & "] "
        End If
        rs.MoveNext
    Loop
    rs.Close
    ListTableNames = "Tables available: " & Left$(s, 1200)
End Function

Private Function ListColumns(ByVal conn As ADODB.Connection, _
                             ByVal table As String) As String
    Dim d As Object, k As Variant, s As String
    Set d = ColumnMap(conn, table)
    For Each k In d.Items
        s = s & "[" & k & "] "
    Next k
    If Len(s) = 0 Then s = "(no columns)"
    ListColumns = "Columns available in [" & table & "]: " & Left$(s, 1500)
End Function

'===================== Runtime diagnostics =====================
' Best effort: the Jet OLE DB provider usually exposes unresolved
' identifiers as parameters of the command after a failed parse.
' PROBE SELECT STATEMENTS ONLY - never action queries.
Private Sub DiagnoseParamError(ByVal conn As ADODB.Connection, ByVal sql As String)
    Dim cmd As ADODB.Command, rs As ADODB.Recordset, p As ADODB.Parameter, s As String
    If UCase$(Left$(Trim$(sql), 6)) <> "SELECT" Then Exit Sub
    On Error Resume Next
    Set cmd = New ADODB.Command
    Set cmd.ActiveConnection = conn
    cmd.CommandType = adCmdText
    cmd.CommandText = sql
    Set rs = cmd.Execute
    If Err.Number <> 0 Then
        Err.Clear
        For Each p In cmd.Parameters
            s = s & IIf(Len(s) > 0, ", ", "") & "[" & p.Name & "]"
        Next p
        If Len(s) > 0 Then
            Debug.Print "Jet could NOT resolve these identifiers (treated as parameters): " & s
        Else
            Debug.Print "Provider did not expose unresolved identifiers. " & _
                        "Use Report_Schema and compare with configuration constants."
        End If
    End If
    If Not rs Is Nothing Then rs.Close
    Set cmd = Nothing
End Sub

' Public utility: dump every table and its columns to Immediate window
Public Sub Report_Schema()
    If Not LoadCfg() Then Exit Sub
    Dim conn As ADODB.Connection, rs As ADODB.Recordset
    Set conn = CurrentProject.Connection
    Set rs = conn.OpenSchema(adSchemaTables)
    Do Until rs.EOF
        If InStr(1, rs.Fields("TABLE_TYPE").Value & "", "SYSTEM", vbTextCompare) = 0 Then
            Debug.Print "[" & rs.Fields("TABLE_NAME").Value & "] " & vbCrLf & _
                        "  " & ListColumns(conn, rs.Fields("TABLE_NAME").Value) & vbCrLf
        End If
        rs.MoveNext
    Loop
    rs.Close
    MsgBox "Schema report printed to Immediate window (Ctrl+G).", vbInformation
End Sub

'===================== DDL helpers =====================
Private Sub EnsureDocFields(ByVal conn As ADODB.Connection)
    If Not ColumnExists(conn, TBL_DOC, "Reporter") Then
        conn.Execute "ALTER TABLE [" & TBL_DOC & "] ADD COLUMN [Reporter] LONG", , adCmdText
    End If
    If Not ColumnExists(conn, TBL_DOC, "modder") Then
        conn.Execute "ALTER TABLE [" & TBL_DOC & "] ADD COLUMN [modder] LONG", , adCmdText
    End If
    If Not ColumnExists(conn, TBL_DOC, "status") Then
        On Error Resume Next
        conn.Execute "ALTER TABLE [" & TBL_DOC & "] ADD COLUMN [status] SMALLINT DEFAULT 0", , adCmdText
        If Err.Number <> 0 Then
            Err.Clear
            conn.Execute "ALTER TABLE [" & TBL_DOC & "] ADD COLUMN [status] SMALLINT", , adCmdText
        End If
        On Error GoTo 0
    End If
End Sub

' All input parameters ByVal - accepts any variable/expression,
' immune to the "ByRef argument type mismatch" error class.
Private Function ColumnExists(ByVal conn As ADODB.Connection, _
                              ByVal table As String, _
                              ByVal colName As String) As Boolean
    Dim d As Object, actual As String
    Set d = ColumnMap(conn, table)
    ColumnExists = FindColumn(d, colName, actual)
End Function

Private Sub EnsureLogTable(ByVal conn As ADODB.Connection)
    If Not TableExists(conn, TBL_LOG) Then
        conn.Execute "CREATE TABLE [" & TBL_LOG & "] (" & _
                     "[ID] AUTOINCREMENT CONSTRAINT PK_MigLog PRIMARY KEY, " & _
                     "[LogTime] DATETIME, [DocID] VARCHAR(255), " & _
                     "[FieldName] VARCHAR(50), [RawValue] VARCHAR(255), " & _
                     "[Result] VARCHAR(255))", , adCmdText
    Else
        EnsureLogColumns conn        ' self-healing for older log tables
    End If
End Sub

' REWRITTEN: parses each spec with InStr/Left$/Mid$ into typed String
' locals before passing them on. No Split(), no Variant pass-through.
Private Sub EnsureLogColumns(ByVal conn As ADODB.Connection)
    Dim spec As Variant, p As Long
    Dim colName As String, colType As String
    For Each spec In Array("LogTime DATETIME", "DocID VARCHAR(255)", _
                           "FieldName VARCHAR(50)", "RawValue VARCHAR(255)", _
                           "Result VARCHAR(255)")
        p = InStr(1, CStr(spec), " ")
        If p > 1 Then
            colName = Left$(CStr(spec), p - 1)
            colType = Mid$(CStr(spec), p + 1)
            If Not ColumnExists(conn, TBL_LOG, colName) Then
                conn.Execute "ALTER TABLE [" & TBL_LOG & "] ADD COLUMN [" & _
                             colName & "] " & colType, , adCmdText
            End If
        End If
    Next spec
End Sub

'===================== User dictionary / matching =====================
Private Sub BuildUserDict(ByVal conn As ADODB.Connection)
    Dim rs As ADODB.Recordset, nm As String, sql As String
    Set m_UserDict = CreateObject("Scripting.Dictionary")
    m_UserDict.CompareMode = vbTextCompare
    Set m_DupDict = CreateObject("Scripting.Dictionary")
    m_DupDict.CompareMode = vbTextCompare

    sql = "SELECT [" & mUserID & "],[" & mUserName & "] FROM [" & TBL_USER & "]"
    If Len(USER_FILTER) > 0 Then sql = sql & " WHERE " & USER_FILTER

    Set rs = New ADODB.Recordset
    rs.Open sql, conn, adOpenForwardOnly, adLockReadOnly, adCmdText
    Do Until rs.EOF
        nm = CleanName(Nz(rs.Fields(1).Value, ""))
        If Len(nm) > 0 Then
            If m_UserDict.Exists(nm) Then
                If Not m_DupDict.Exists(nm) Then m_DupDict.Add nm, m_UserDict(nm)
            Else
                m_UserDict.Add nm, rs.Fields(0).Value
            End If
        End If
        rs.MoveNext
    Loop
    rs.Close
End Sub

' Returns matched ID. matchState: 0 = empty source, 1 = matched, -1 = no match
Private Function ResolveUser(ByVal rawVal As Variant, _
                             ByRef matchState As Long, ByRef note As String) As Variant
    Dim s As String, parts() As String, i As Long, nm As String
    matchState = 0: note = ""
    ResolveUser = Null
    If IsNull(rawVal) Then Exit Function
    s = CleanName(CStr(rawVal))
    If Len(s) = 0 Then Exit Function

    parts = SplitNameParts(s)
    For i = LBound(parts) To UBound(parts)
        nm = CleanName(parts(i))
        If Len(nm) > 0 Then
            If m_UserDict.Exists(nm) Then
                matchState = 1
                If m_DupDict.Exists(nm) Then note = "duplicate name, first ID=" & m_DupDict(nm)
                ResolveUser = m_UserDict(nm)
                Exit Function
            End If
        End If
    Next i
    matchState = -1
End Function

' REWRITTEN: hand-written tokenizer. Deliberately does NOT call bare
' Split(), so a legacy UDF named Split in this database cannot break it.
Private Function SplitNameParts(ByVal s As String) As String()
    Dim t As String, i As Long, n As Long
    Dim cur As String, out() As String
    t = s
    t = Replace(t, ",", "|")
    t = Replace(t, ";", "|")
    t = Replace(t, " ", "|")
    t = Replace(t, vbCr, "|")
    t = Replace(t, vbLf, "|")
    t = Replace(t, vbTab, "|")
    t = Replace(t, ChrW(&HFF0C), "|")   ' full-width comma
    t = Replace(t, ChrW(&H3001), "|")   ' enumeration comma
    t = Replace(t, ChrW(&HFF1B), "|")   ' full-width semicolon
    t = Replace(t, ChrW(&HFF0F), "|")   ' full-width slash
    t = Replace(t, ChrW(&H3000), "|")   ' ideographic space
    If Len(t) = 0 Then
        ReDim out(0 To 0)
        SplitNameParts = out
        Exit Function
    End If
    ReDim out(0 To Len(t))
    cur = ""
    For i = 1 To Len(t)
        If Mid$(t, i, 1) = "|" Then
            If Len(cur) > 0 Then
                out(n) = cur: n = n + 1: cur = ""
            End If
        Else
            cur = cur & Mid$(t, i, 1)
        End If
    Next i
    If Len(cur) > 0 Then
        out(n) = cur: n = n + 1
    End If
    If n = 0 Then n = 1
    ReDim Preserve out(0 To n - 1)
    SplitNameParts = out
End Function

Private Function CleanName(ByVal s As String) As String
    Dim t As String
    t = Replace(s, ChrW(&H3000), " ")
    t = Replace(t, vbTab, " ")
    Do While InStr(t, "  ") > 0
        t = Replace(t, "  ", " ")
    Loop
    CleanName = Trim$(t)
End Function

'===================== Status mapping =====================
Private Function MapStatus(ByVal vSp As Variant, ByVal vBtg As Variant, _
                           ByRef invalidCombo As Boolean) As Long
    Dim sp As Boolean, btg As Boolean
    sp = ToBool(vSp): btg = ToBool(vBtg)
    invalidCombo = False
    If Not sp Then
        invalidCombo = btg
        MapStatus = 0
    ElseIf btg Then
        MapStatus = 2
    Else
        MapStatus = 1
    End If
End Function

Private Function ToBool(ByVal v As Variant) As Boolean
    If IsNull(v) Then Exit Function
    On Error Resume Next
    ToBool = (v <> 0)
    On Error GoTo 0
End Function

'===================== Log =====================
Private Sub WriteLog(ByVal conn As ADODB.Connection, ByVal docID As Variant, _
                     ByVal fieldName As String, ByVal rawValue As String, _
                     ByVal result As String)
    conn.Execute "INSERT INTO [" & TBL_LOG & "] " & _
                 "([LogTime],[DocID],[FieldName],[RawValue],[Result]) VALUES (" & _
                 "Now(),'" & EscSql(Left$(CStr(Nz(docID, "")), 250)) & "','" & _
                 EscSql(Left$(fieldName, 50)) & "','" & _
                 EscSql(Left$(rawValue, 250)) & "','" & _
                 EscSql(Left$(result, 250)) & "')", , adCmdText
End Sub

Private Function EscSql(ByVal s As String) As String
    EscSql = Replace(s, "'", "''")
End Function

'===================== Backup / verify =====================
Public Sub Backup_DocTable()
    If Not LoadCfg() Then Exit Sub
    Dim conn As ADODB.Connection, bak As String
    Set conn = CurrentProject.Connection
    bak = TBL_DOC & "_BAK_" & Format$(Now(), "yyyymmdd_hhnnss")
    conn.Execute "SELECT * INTO [" & bak & "] FROM [" & TBL_DOC & "]", , adCmdText
    MsgBox "Backup table created: " & bak, vbInformation, "Backup"
End Sub

' Hardened: falls back to default field names when the module-level
' resolved names are empty (e.g. Verify run standalone before migration).
Public Sub Verify_Doc_Migration()
    If Not LoadCfg() Then Exit Sub
    Dim conn As ADODB.Connection, rs As ADODB.Recordset, msg As String
    Dim rep As String, modder As String, st As String
    On Error GoTo ErrHandler
    Set conn = CurrentProject.Connection
    rep = IIf(Len(mReporter) > 0, mReporter, "Reporter")
    modder = IIf(Len(mModder) > 0, mModder, "modder")
    st = IIf(Len(mStatus) > 0, mStatus, "status")

    Set rs = New ADODB.Recordset
    rs.Open "SELECT [" & st & "], Count(*) AS C FROM [" & TBL_DOC & "] GROUP BY [" & st & "]", _
            conn, adOpenForwardOnly, adLockReadOnly, adCmdText
    Do Until rs.EOF
        msg = msg & "status=" & Nz(rs.Fields(0).Value, "NULL") & _
              ": " & rs.Fields("C").Value & " records" & vbCrLf
        rs.MoveNext
    Loop
    rs.Close

    Set rs = New ADODB.Recordset
    rs.Open "SELECT Count(*) AS C FROM [" & TBL_DOC & "] WHERE [" & rep & "] IS NULL", _
            conn, adOpenForwardOnly, adLockReadOnly, adCmdText
    msg = msg & "Reporter is NULL: " & rs.Fields("C").Value & " records" & vbCrLf
    rs.Close

    Set rs = New ADODB.Recordset
    rs.Open "SELECT Count(*) AS C FROM [" & TBL_DOC & "] WHERE [" & modder & "] IS NULL", _
            conn, adOpenForwardOnly, adLockReadOnly, adCmdText
    msg = msg & "modder is NULL: " & rs.Fields("C").Value & " records"
    rs.Close

    Debug.Print msg
    MsgBox msg, vbInformation, "Migration Check"
    Exit Sub
ErrHandler:
    MsgBox "Verify failed. Error " & Err.Number & ": " & Err.Description & vbCrLf & _
           "If it mentions a parameter, run Report_Schema first - this copy's " & _
           "field names may differ from the configuration constants.", _
           vbExclamation, "Migration Check"
End Sub

