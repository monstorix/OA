<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_xlsx.asp — 串联单 XLSX 模板导出（硬布局 doc 的补充机制）
' 用法：GET ?id=<串联单id>；模板文件 = templates/rundown.xlsx（模板与栏目管理页上传）。
' 模板令牌：单头 {sitename} {date} {title} {col} {totdur}；
'   条目块 {i_seq} {i_colname} {i_title} {i_reporter} {i_duration} {i_source} {i_remark}
'   （含 {i_*} 的连续行＝条目块，系统按条数克隆并保留模板全部样式/合并/行高）。
' 输出：原生 .xlsx 二进制下载（SendBinary），布局与模板逐格一致。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If
If Not RnReady() Then
    RnRelease
    Response.Redirect "rundown.asp?msg=fail"
    Response.End
End If

Dim id, rsL, rdTitle, rdDateS, rdCol, rdTplId, tplArr
Dim itIds, itCols, itTitles, itReps, itDurs, itSrcs, itRems, itCnt
Dim strSql, siteName

id = RnValLng(Request.QueryString("id"))
If id <= 0 Then
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If

Set rsL = RnQ("SELECT title, tpl_id, colname, DATE_FORMAT(rdate, '%Y-%m-%d') AS rdateS FROM rundown WHERE id=" & id)
If rsL.EOF Then
    rsL.Close
    Set rsL = Nothing
    RnRelease
    Response.Redirect "rundown.asp"
    Response.End
End If
rdTitle = rsL("title") & ""
rdTplId = RnValLng(rsL("tpl_id"))
rdCol = rsL("colname") & ""
rdDateS = rsL("rdateS") & ""
rsL.Close
Set rsL = Nothing

' 模板元数据（总时长口径随打印页：仅启用 duration 列才输出 {totdur}）
tplArr = RnTplById(rdTplId)
If Not IsArray(tplArr) Then
    Set rsL = RnQ("SELECT id FROM rundown_tpl ORDER BY id LIMIT 1")
    If Not rsL.EOF Then
        tplArr = RnTplById(CLng(rsL("id") & ""))
    End If
    rsL.Close
    Set rsL = Nothing
End If

' 条目装载（与打印页同口径：条目栏目留空继承整单栏目）
itCnt = 0
ReDim itIds(199)
ReDim itCols(199)
ReDim itTitles(199)
ReDim itReps(199)
ReDim itDurs(199)
ReDim itSrcs(199)
ReDim itRems(199)
strSql = "SELECT id, colname, title, reporter, duration, source, remark FROM rundown_item WHERE rundown_id=" & id
strSql = strSql & " ORDER BY sortno, id"
Set rsL = RnQ(strSql)
Do While Not rsL.EOF
    If itCnt > 199 Then Exit Do
    itIds(itCnt) = CLng(rsL("id") & "")
    itCols(itCnt) = rsL("colname") & ""
    If itCols(itCnt) = "" Then itCols(itCnt) = rdCol
    itTitles(itCnt) = rsL("title") & ""
    itReps(itCnt) = rsL("reporter") & ""
    itDurs(itCnt) = rsL("duration") & ""
    itSrcs(itCnt) = rsL("source") & ""
    itRems(itCnt) = rsL("remark") & ""
    itCnt = itCnt + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing
RnRelease

siteName = SiteYamlValue("site.name", "融媒体稿件系统")
Dim totDurTxt, badDurCnt, totSec, rdItems2, pk2
totDurTxt = ""
If IsArray(tplArr) Then
    If RnColOn(tplArr, "duration") Then
        ReDim rdItems2(199)
        For pk2 = 0 To itCnt - 1
            rdItems2(pk2) = Array(itIds(pk2), pk2 + 1, 1, 0, itCols(pk2), itTitles(pk2), itReps(pk2), itDurs(pk2), itSrcs(pk2), itRems(pk2))
        Next
        totSec = RnDurSum(rdItems2, itCnt, badDurCnt)
        totDurTxt = RnDurHuman(totSec)
        If badDurCnt > 0 Then
            totDurTxt = totDurTxt & "（另有 " & badDurCnt & " 条时长待核）"
        End If
    End If
End If

' —— 模板文件就绪检查 ——
Dim fso, tplRel
tplRel = "templates/rundown.xlsx"
Set fso = Server.CreateObject("G3FILES")
If Not fso.Exists(tplRel) Then
    Response.Redirect "rundown_print.asp?id=" & id
    Response.End
End If

' —— 条目字段值（suffix：seq/colname/title/reporter/duration/source/remark）——
Function ItemVal(ByVal suffix, ByVal itIdx)
    ItemVal = ""
    Select Case suffix
        Case "seq"
            ItemVal = itIdx + 1
        Case "colname"
            ItemVal = itCols(itIdx)
        Case "title"
            ItemVal = itTitles(itIdx)
        Case "reporter"
            ItemVal = itReps(itIdx)
        Case "duration"
            ItemVal = itDurs(itIdx)
        Case "source"
            ItemVal = itSrcs(itIdx)
        Case "remark"
            ItemVal = itRems(itIdx)
    End Select
End Function

' XML 文本节点转义
Function XEsc(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "&", "&amp;")
    t = Replace(t, "<", "&lt;")
    t = Replace(t, ">", "&gt;")
    XEsc = t
End Function

' 单头令牌替换（sheet XML 与 sharedStrings 都要过一遍：真实 Excel 的字符串在 sst）
Function HeadFill(ByVal s)
    Dim t
    t = s
    t = Replace(t, "{sitename}", XEsc(siteName))
    t = Replace(t, "{date}", XEsc(rdDateS))
    t = Replace(t, "{title}", XEsc(rdTitle))
    t = Replace(t, "{colname}", XEsc(rdCol))
    t = Replace(t, "{col}", XEsc(rdCol))
    t = Replace(t, "{totdur}", XEsc(totDurTxt))
    HeadFill = t
End Function

' ================= 填充主流程 =================
Dim zip, wrkDir, outDir, outRel, outAbs, outName, ep
Set zip = Server.CreateObject("G3ZIP")
Response.Buffer = False

' 每请求独立工作目录（时间戳+随机尾，便于超期清扫）
ep = 0
On Error Resume Next
Dim g3d
Set g3d = Server.CreateObject("G3DATE")
ep = CLng(g3d.TimeUnix(Now))
Set g3d = Nothing
On Error GoTo 0
If ep <= 0 Then ep = CLng(Timer())
Randomize
wrkDir = "templates/wrk/w" & ep & "_" & CLng(Rnd() * 899999 + 100000)
outDir = "templates/out"
If Not fso.Exists("templates/wrk") Then fso.Mkdir "templates/wrk"
If Not fso.Exists(outDir) Then fso.Mkdir outDir
outName = "rd" & id & "_" & ep & "_" & CLng(Rnd() * 899999 + 100000) & ".xlsx"
outRel = outDir & "/" & outName

' —— 超期清扫（10 分钟前的产物/工作目录；FSO 枚举，失败静默跳过）——
On Error Resume Next
Dim fsoCls, fldOut, fldWrk, f1, d1
Set fsoCls = Server.CreateObject("Scripting.FileSystemObject")
Set fldOut = fsoCls.GetFolder("/opt/axonasp/www/OA/templates/out")
For Each f1 In fldOut.Files
    If DateDiff("s", f1.DateLastModified, Now) > 600 Then fsoCls.DeleteFile f1.Path, True
Next
Set fldWrk = fsoCls.GetFolder("/opt/axonasp/www/OA/templates/wrk")
For Each d1 In fldWrk.SubFolders
    If DateDiff("s", d1.DateLastModified, Now) > 600 Then fsoCls.DeleteFolder d1.Path, True
Next
Set fsoCls = Nothing
On Error GoTo 0

' —— 1. 解包（逐条目 ExtractFile，镜像条目名集合供重打包）——
Dim zipCnt, entryNames, lst, ei
zipCnt = -1
ReDim entryNames(0)
If zip.Open(tplRel) Then
    zipCnt = zip.Count
    lst = zip.List()
    ReDim entryNames(zipCnt - 1)
    For ei = 0 To zipCnt - 1
        entryNames(ei) = lst(ei)
        zip.ExtractFile lst(ei), wrkDir
    Next
    zip.Close
End If
If zipCnt <= 0 Then
    Response.Redirect "rundown_print.asp?id=" & id
    Response.End
End If

' —— 2. sharedStrings（真实 Excel 的字符串表；可能不存在）——
Dim sstRaw, sstPath, sstMod
sstPath = wrkDir & "/xl/sharedStrings.xml"
sstRaw = ""
sstMod = ""
If fso.Exists(sstPath) Then
    sstRaw = fso.Read(sstPath, "utf-8")
End If

' —— 单元格文本解析（inlineStr 直读；t="s" 查 sharedStrings）——
Dim sstArr, sstCnt
sstCnt = 0
ReDim sstArr(9999)
If sstRaw <> "" Then
    Dim reSI, mSI, si1, reT0, mT0
    Set reSI = New RegExp
    reSI.Pattern = "<si>(.*?)</si>"
    reSI.Global = True
    Set mSI = reSI.Execute(sstRaw)
    For Each si1 In mSI
        If sstCnt > 9998 Then Exit For
        Set reT0 = New RegExp
        reT0.Pattern = "<t[^>]*>(.*?)</t>"
        reT0.Global = True
        Set mT0 = reT0.Execute(si1.SubMatches(0))
        If mT0.Count > 0 Then
            sstArr(sstCnt) = mT0(0).SubMatches(0)
            sstCnt = sstCnt + 1
        End If
    Next
End If

Function CellText(ByVal cellXml)
    CellText = ""
    If InStr(cellXml, "t=""inlineStr""") > 0 Then
        Dim reT2, mT2
        Set reT2 = New RegExp
        reT2.Pattern = "<t[^>]*>(.*?)</t>"
        reT2.Global = True
        Set mT2 = reT2.Execute(cellXml)
        If mT2.Count > 0 Then CellText = mT2(0).SubMatches(0)
    ElseIf InStr(cellXml, "t=""s""") > 0 Then
        Dim reV, mV, idx2
        Set reV = New RegExp
        reV.Pattern = "<v>(\d+)</v>"
        Set mV = reV.Execute(cellXml)
        If mV.Count > 0 Then
            idx2 = CLng(mV(0).SubMatches(0))
            If idx2 < sstCnt Then CellText = sstArr(idx2)
        End If
    End If
End Function

' —— 3. 逐工作表填充（含 {i_*} 块的表才处理；其余表原样保留）——
Dim reCell, reRow, reRowAttr, reColRef, reTok, reAny
Set reCell = New RegExp
reCell.Pattern = "(<c\b[^>]*?)(/>|>.*?</c>)"
reCell.Global = True
Set reRow = New RegExp
reRow.Pattern = "<row r=""(\d+)""[^>]*>.*?</row>"
reRow.Global = True
Set reRowAttr = New RegExp
reRowAttr.Pattern = "^<row r=""\d+"""
Set reColRef = New RegExp
reColRef.Pattern = "r=""([A-Z]+)(\d+)"""
Set reTok = New RegExp
reTok.Pattern = "\{(i_[a-z_]+)\}"
Set reAny = New RegExp
reAny.Pattern = "r=""([A-Z]*)(\d+)"""
reAny.Global = True

Dim shName, shXml, mRow, rCnt, rowsArr, blkStart, blkEnd, blkRows, k2
Dim newSh, genRows, gi, bi, rowXml, newRn, sb, mc3, c3, cXml, cAttr, cRefM
Dim cCol, cTxt, tok, v2, reAttr, attr2, tailShift, preRows, tailOut
Dim headPart, tailPart, p1, p2, maxRn, mm3, rm3
Dim mcOut, mcCnt, reMC, mMC, m5, sR, eR, offA, offB, reMCS
Dim reDimn, buf, pos, m4
Dim shFilled, anyFilled
anyFilled = False

For ei = 0 To zipCnt - 1
    shName = entryNames(ei)
    If Left(shName, 14) = "xl/worksheets/" And Right(shName, 4) = ".xml" Then
        shXml = fso.Read(wrkDir & "/" & shName, "utf-8")
        Set mRow = reRow.Execute(shXml)
        rCnt = mRow.Count
        If rCnt > 0 Then
            ReDim rowsArr(rCnt - 1)
            For k2 = 0 To rCnt - 1
                rowsArr(k2) = mRow(k2).Value
            Next
            ' 条目块定位：含 {i_* 的连续行段
            blkStart = -1
            blkEnd = -1
            For k2 = 0 To rCnt - 1
                Dim mc2, c2b, hasTok
                hasTok = False
                Set mc2 = reCell.Execute(rowsArr(k2))
                For Each c2b In mc2
                    If InStr(CellText(c2b.Value), "{i_") > 0 Then
                        hasTok = True
                        Exit For
                    End If
                Next
                If hasTok Then
                    If blkStart < 0 Then blkStart = k2
                    blkEnd = k2
                End If
            Next
            If blkStart >= 0 Then
                blkRows = blkEnd - blkStart + 1
                tailShift = (itCnt - 1) * blkRows
                ' 条目块克隆（占位符格→inlineStr 值；静态格仅移 ref；行号位移）
                genRows = ""
                For gi = 0 To itCnt - 1
                    For bi = blkStart To blkEnd
                        rowXml = rowsArr(bi)
                        newRn = CLng(mRow(bi).SubMatches(0)) + gi * blkRows
                        rowXml = reRowAttr.Replace(rowXml, "<row r=""" & newRn & """")
                        sb = ""
                        Set mc3 = reCell.Execute(rowXml)
                        For Each c3 In mc3
                            cXml = c3.Value
                            cAttr = c3.SubMatches(0)
                            Set cRefM = reColRef.Execute(cAttr)
                            If cRefM.Count > 0 Then
                                cCol = cRefM(0).SubMatches(0)
                            Else
                                cCol = "A"
                            End If
                            cTxt = CellText(cXml)
                            tok = ""
                            If InStr(cTxt, "{i_") > 0 Then
                                Dim mTk0
                                Set mTk0 = reTok.Execute(cTxt)
                                If mTk0.Count > 0 Then tok = mTk0(0).SubMatches(0)
                            End If
                            Dim reAttrL
                            Set reAttrL = New RegExp
                            reAttrL.Pattern = "r=""[A-Z]+\d+"""
                            If tok <> "" Then
                                v2 = ItemVal(Mid(tok, 3), gi)
                                ' attr2（捕获组1）本身已含 "<c" 前缀，直接接属性
                                attr2 = reAttrL.Replace(cAttr, "r=""" & cCol & newRn & """")
                                If InStr(attr2, "t=""") = 0 Then attr2 = attr2 & " t=""inlineStr"""
                                attr2 = Replace(Replace(attr2, "t=""s""", "t=""inlineStr"""), "t=""n""", "t=""inlineStr""")
                                sb = sb & attr2 & "><is><t xml:space=""preserve"">" & XEsc(v2) & "</t></is></c>"
                            Else
                                sb = sb & reAttrL.Replace(cXml, "r=""" & cCol & newRn & """")
                            End If
                        Next
                        genRows = genRows & Left(rowXml, InStr(rowXml, ">")) & sb & "</row>"
                    Next
                Next
                ' 块前保留 / 块后整体位移
                preRows = ""
                tailOut = ""
                maxRn = 0
                For k2 = 0 To rCnt - 1
                    Set rm3 = New RegExp
                    rm3.Pattern = "^<row r=""(\d+)"""
                    Set mm3 = rm3.Execute(rowsArr(k2))
                    If CLng(mm3(0).SubMatches(0)) > maxRn Then maxRn = CLng(mm3(0).SubMatches(0))
                    If k2 < blkStart Then
                        preRows = preRows & rowsArr(k2)
                    ElseIf k2 > blkEnd Then
                        rowXml = rowsArr(k2)
                        Set m4 = reAny.Execute(rowXml)
                        buf = ""
                        pos = 1
                        Dim m4e
                        For Each m4e In m4
                            buf = buf & Mid(rowXml, pos, m4e.FirstIndex + 1 - pos)
                            buf = buf & "r=""" & m4e.SubMatches(0) & (CLng(m4e.SubMatches(1)) + tailShift) & """"
                            pos = m4e.FirstIndex + Len(m4e.Value) + 1
                        Next
                        buf = buf & Mid(rowXml, pos)
                        tailOut = tailOut & buf
                    End If
                Next
                ' 前后缀拆分
                p1 = InStr(shXml, "<row ")
                p2 = InStrRev(shXml, "</row>") + 6
                headPart = Left(shXml, p1 - 1)
                tailPart = Mid(shXml, p2)
                ' mergeCells：块内逐条克隆 / 块后位移 / 块前保留
                mcOut = ""
                mcCnt = 0
                Set reMC = New RegExp
                reMC.Pattern = "<mergeCell ref=""([A-Z]+)(\d+):([A-Z]+)(\d+)""/>"
                reMC.Global = True
                Set mMC = reMC.Execute(tailPart)
                For Each m5 In mMC
                    sR = CLng(m5.SubMatches(1))
                    eR = CLng(m5.SubMatches(3))
                    If eR <= CLng(mRow(blkEnd).SubMatches(0)) And sR >= CLng(mRow(blkStart).SubMatches(0)) Then
                        For gi = 0 To itCnt - 1
                            offA = sR + gi * blkRows
                            offB = eR + gi * blkRows
                            mcOut = mcOut & "<mergeCell ref=""" & m5.SubMatches(0) & offA & ":" & m5.SubMatches(2) & offB & """/>"
                            mcCnt = mcCnt + 1
                        Next
                    ElseIf sR > CLng(mRow(blkEnd).SubMatches(0)) Then
                        offA = sR + tailShift
                        offB = eR + tailShift
                        mcOut = mcOut & "<mergeCell ref=""" & m5.SubMatches(0) & offA & ":" & m5.SubMatches(2) & offB & """/>"
                        mcCnt = mcCnt + 1
                    Else
                        mcOut = mcOut & m5.Value
                        mcCnt = mcCnt + 1
                    End If
                Next
                If InStr(tailPart, "<mergeCells") > 0 Then
                    Set reMCS = New RegExp
                    reMCS.Pattern = "<mergeCells count=""\d+"">.*?</mergeCells>"
                    tailPart = reMCS.Replace(tailPart, "<mergeCells count=""" & mcCnt & """>" & mcOut & "</mergeCells>")
                End If
                ' dimension 重算（dimension 在 headPart；Global 防误伤）
                Set reDimn = New RegExp
                reDimn.Pattern = "ref=""[A-Z]+\d+:[A-Z]+\d+"""
                reDimn.Global = True
                headPart = reDimn.Replace(headPart, "ref=""A1:F" & (maxRn + tailShift) & """")
                newSh = headPart & preRows & genRows & tailOut & tailPart
                shFilled = True
            Else
                shFilled = False
                newSh = shXml
            End If
            ' 单头令牌替换 + 回写
            newSh = HeadFill(newSh)
            fso.Write wrkDir & "/" & shName, newSh, "utf-8"
            If shFilled Then anyFilled = True
        End If
    End If
Next

' sharedStrings 单头令牌替换（真实 Excel 模板的表头字符串在此）
If sstRaw <> "" Then
    sstMod = HeadFill(sstRaw)
    If sstMod <> sstRaw Then
        fso.Write sstPath, sstMod, "utf-8"
    End If
End If

' —— 4. 重打包（镜像条目名：改过的 sheet/sst 走 AddText，其余 AddFile 原字节）——
If fso.Exists(outRel) Then fso.Delete outRel
Dim zOk
zOk = False
If zip.Create(outRel) Then
    For ei = 0 To zipCnt - 1
        shName = entryNames(ei)
        If (Left(shName, 14) = "xl/worksheets/" And Right(shName, 4) = ".xml") Or shName = "xl/sharedStrings.xml" Then
            zip.AddText shName, fso.Read(wrkDir & "/" & shName, "utf-8")
        Else
            zip.AddFile wrkDir & "/" & shName, shName
        End If
    Next
    zip.Close
    zOk = True
End If

' 工作目录清运（best-effort；残留由超期清扫兜底）
On Error Resume Next
fso.Delete wrkDir
On Error GoTo 0

' —— 5. 下发（SendBinary 二进制流；Content-Disposition 附 ASCII 名）——
If zOk And fso.Exists(outRel) Then
    Response.ContentType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    Response.AddHeader "Content-Disposition", "attachment; filename=""rundown_" & id & ".xlsx"""
    Dim upl, sentOk
    sentOk = False
    On Error Resume Next
    Set upl = Server.CreateObject("Persits.Upload")
    If Err.Number = 0 Then
        upl.SendBinary "/opt/axonasp/www/OA/" & outRel, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        If Err.Number = 0 Then sentOk = True
        Err.Clear
    End If
    On Error GoTo 0
    If Not sentOk Then
        Response.Clear
        Response.Redirect "rundown_print.asp?id=" & id
    End If
Else
    Response.Redirect "rundown_print.asp?id=" & id
End If
%>
