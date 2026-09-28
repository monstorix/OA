Attribute VB_Name = "ExportOLE"
Option Compare Database
Option Explicit

'=====================================================================
' Extract OLE BLOB documents (Word 97-2003 / CFB format) stored in
' Access, strip the Access OLE wrapper header if present, and save
' each document to disk. Uses ADO (64-bit compatible).
'
' [MIGRATION TOOLKIT] Step 2 of 5 -- see migrate/README.md
' Order: (1) DataMigrate.bas -> (2) this module -> (3) ExportDocMeta.bas
'        -> (4) migrate.cmd meta  -> (5) migrate.cmd convert
' Always work on a COPY of the legacy database; keep the original read-only.
' Paths and table/column names come from migrate.config.ini (single source, read
' via MigrateConfig.bas). Only CFG_INI is kept here; migrate.cmd check compares
' it with the toolkit location.
'=====================================================================

'---------------- Config (single source: migrate.config.ini) -------------------
Private Const CFG_INI As String = "D:\Migrate\toolkit\migrate.config.ini"

Private CFG_OUT_DIR As String
Private CFG_TABLE As String
Private CFG_ID_COL As String
Private CFG_BLOB_COL As String

Private Function LoadCfg() As Boolean
    Dim missing As String
    LoadCfg = False
    If Not CfgLoadChecked(CFG_INI, "ExportedFiles,DocTable,DocIdCol,BlobCol", missing) Then
        MsgBox CfgMissingMsg(CFG_INI) & vbCrLf & vbCrLf & _
               "Required keys: ExportedFiles, DocTable, DocIdCol, BlobCol" & _
               IIf(Len(missing) > 0, vbCrLf & "Missing: " & missing, ""), vbCritical, "ExportOLE"
        Exit Function
    End If
    CFG_OUT_DIR = CfgGet("ExportedFiles")
    CFG_TABLE = CfgGet("DocTable")
    CFG_ID_COL = CfgGet("DocIdCol")
    CFG_BLOB_COL = CfgGet("BlobCol")
    If Right$(CFG_OUT_DIR, 1) <> "\" Then CFG_OUT_DIR = CFG_OUT_DIR & "\"
    LoadCfg = True
End Function
'------------------------------------------------------------------------------
Public Sub ExtractOLEObjects()
    If Not LoadCfg() Then Exit Sub
    Dim rs As ADODB.Recordset
    Dim blob() As Byte
    Dim filePath As String
    Dim outFolder As String
    Dim isDoc As Boolean

    outFolder = CFG_OUT_DIR

    ' Make sure the output folder exists
    If Len(Dir$(outFolder, vbDirectory)) = 0 Then MkDir outFolder

    ' ADO requires an explicit object instance
    ' (unlike DAO, where OpenRecordset creates the object implicitly)
    Set rs = New ADODB.Recordset

    ' Forward-only / read-only cursor is sufficient for sequential export
    rs.Open "SELECT " & CFG_ID_COL & ", " & CFG_BLOB_COL & " FROM " & CFG_TABLE & _
            " WHERE " & CFG_BLOB_COL & " Is Not Null", _
            CurrentProject.Connection, _
            adOpenForwardOnly, adLockReadOnly, adCmdText

    Do While Not rs.EOF
        If Not IsNull(rs!DocContent) Then
            blob = rs!DocContent

            ' Locate and strip the Access OLE wrapper header (Word-specific check)
            blob = ExtractWordDoc(blob, isDoc)

            filePath = outFolder & CStr(rs.Fields(CFG_ID_COL).Value) & IIf(isDoc, ".doc", ".bin")
            SaveBytes filePath, blob

            If isDoc Then
                Debug.Print "Extracted: " & filePath
            Else
                Debug.Print "WARNING: Word signature not found; exported raw bytes to: " & filePath
            End If
        End If
        rs.MoveNext
    Loop

    rs.Close
    Set rs = Nothing
End Sub

'=====================================================================
' Core: strip the Access OLE wrapper header by locating the CFB
' signature of the embedded Word 97-2003 (.doc) file.
' isDoc returns True when the .doc body was successfully located.
'=====================================================================
Private Function ExtractWordDoc(data() As Byte, ByRef isDoc As Boolean) As Byte()
    Dim cut As Long

    isDoc = False

    ' Case A: raw binary stored programmatically (AppendChunk etc.)
    ' The CFB signature sits at offset 0 - no stripping needed (fast path)
    If UBound(data) >= 7 Then
        If IsCfbSignature(data, 0) Then
            isDoc = True
            ExtractWordDoc = data
            Exit Function
        End If
    End If

    ' Case B: data wrapped by Access "Insert Object":
    '   [Access OLE header, variable length] [class name]
    '   [possible WMF/EMF preview metafile] [.doc body: D0 CF 11 E0 ...]
    ' The wrapper itself is NOT a compound file, so the first occurrence
    ' of the CFB signature marks the real start of the .doc body.
    cut = FindSig(data, CfbSignature())
    If cut > 0 Then
        isDoc = True
        ExtractWordDoc = SliceBytes(data, cut)
    Else
        ' Signature not found: export as-is for manual inspection
        ExtractWordDoc = data
    End If
End Function

' Fixed 8-byte Compound File Binary (CFB) signature
Private Function CfbSignature() As Variant
    CfbSignature = Array(&HD0, &HCF, &H11, &HE0, &HA1, &HB1, &H1A, &HE1)
End Function

' True if the 8 bytes at 'pos' match the CFB signature
Private Function IsCfbSignature(data() As Byte, ByVal pos As Long) As Boolean
    IsCfbSignature = (data(pos) = &HD0) And (data(pos + 1) = &HCF) And _
                     (data(pos + 2) = &H11) And (data(pos + 3) = &HE0) And _
                     (data(pos + 4) = &HA1) And (data(pos + 5) = &HB1) And _
                     (data(pos + 6) = &H1A) And (data(pos + 7) = &HE1)
End Function

' Search 'sig' inside 'data'; return 0-based position, or -1 if not found
Private Function FindSig(data() As Byte, sig As Variant) As Long
    Dim i As Long, j As Long
    For i = 0 To UBound(data) - UBound(sig)
        For j = 0 To UBound(sig)
            If data(i + j) <> sig(j) Then Exit For
        Next j
        If j > UBound(sig) Then FindSig = i: Exit Function
    Next i
    FindSig = -1
End Function

' Return the bytes from 'startPos' to the end.
' Implemented with ADODB.Stream: no Win32 API declarations needed on
' 64-bit, and orders of magnitude faster than a byte-by-byte loop.
Private Function SliceBytes(data() As Byte, ByVal startPos As Long) As Byte()
    Dim st As ADODB.Stream
    Set st = New ADODB.Stream
    st.Type = adTypeBinary
    st.Open
    st.Write data
    st.Position = startPos
    SliceBytes = st.Read            ' read from startPos to the end
    st.Close
End Function

' Write a byte array to disk
Private Sub SaveBytes(ByVal path As String, data() As Byte)
    Dim f As Integer
    f = FreeFile
    Open path For Binary Access Write As #f
    Put #f, , data
    Close #f
End Sub

