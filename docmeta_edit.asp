<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docmeta_edit.asp — 审播单打印页快速编辑的稿件元数据批量回写端点（Ajax，POST 表单）
'
' 入参（form-urlencoded，fetch FormData）：n 行；i<k>（doc id）+ 按需：
'   t<k>  —— 稿件标题（非空才更新；长度 ≤200）
'   g<k>  —— 播出时间（yyyy-mm-dd，IsDate 校验；空=不更新）
'   s<k>  —— 审稿状态（0 未审 / 1 已通过 / 2 未通过；空=不更新）
'   y<k>  —— 稿件类型（0 标准 / 1 新媒；空=不更新）
'   rm<k> + rc<k> —— 记者全量同步（成对提交，任一出现即执行）：
'            rm=主记者 uid（改派目标；"0"=维持现主）；rc=合作记者 uid CSV（可空）。
'            绑定同步语义（与编辑页代传同款）：新主 upsert 绑定；**原主记者绑定
'            永远保留**（其用稿分不丢，改派后自然变为合作记者）；合作集按 rc
'            增删，已存在绑定不动（分数保留）。
'   tt<k> + tc<k> —— 标签替换（二者成对提交，任一出现即按「双维全量替换」执行：
'            tt=类型标签 id（0=清除类型；tags.kind=2 一稿一个）；tc=专栏标签 id
'            CSV（空=清除全部专栏；tags.kind=3 可多个）——与 doctag/编辑页语义一致
' 边界（用户口径）：**只改元数据，绝不触碰 DocContent 正文**；标题本体入库，
' 模板前缀属渲染层（打印页显示态含前缀，保存后页面刷新重渲染）。
' 权限：编辑（bj）/管理员（admin）。返回 JSON {ok,saved,fail}/{ok:false,msg}。
' 【引擎规避】禁单行 If/Then/Else 双分支；SQL 短语句分段；值全部白名单化
' （title 经 SqlStr、其余枚举/日期/纯数字），两路同一条字面 SQL。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

Function JStr(ByVal s)
    Dim t, j, h
    t = s & ""
    t = Replace(t, "\", "\\")
    For j = 1 To 31
        If j <> 9 And j <> 10 And j <> 13 Then
            If InStr(t, Chr(j)) > 0 Then
                h = Hex(j)
                If Len(h) = 1 Then h = "0" & h
                t = Replace(t, Chr(j), "\u00" & h)
            End If
        End If
    Next
    t = Replace(t, """", "\""")
    t = Replace(t, Chr(13), "\r")
    t = Replace(t, Chr(10), "\n")
    t = Replace(t, Chr(9), "\t")
    JStr = """" & t & """"
End Function

Sub Fail(ByVal m)
    CloseConn
    Set conn = Nothing
    Response.Write "{""ok"":false,""msg"":" & JStr(m) & "}"
    Response.End
End Sub

Function PureDigits(ByVal s)
    Dim j
    PureDigits = True
    For j = 1 To Len(s)
        If InStr("0123456789", Mid(s, j, 1)) = 0 Then
            PureDigits = False
            Exit Function
        End If
    Next
End Function

Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = t
End Function

' 单语句执行（字面 SQL 两路一致：g3.Exec 失败静默 → GetError 判定 → 回退 ADODB；
' off 模式且 g3 不可用 = 无可用写路，返回 False。
' ⚠ VBScript 提前 Exit Function 必须先给函数名赋值——曾因 g3 成功分支直接
' Exit 未赋值，所有成功操作被误判 False（实测：副作用已发生却报「保存未成功」））
Function ExecOne(ByVal sql)
    Dim okE
    okE = False
    If g3Ready Then
        On Error Resume Next
        Err.Clear
        g3.Exec sql
        If Err.Number = 0 And g3.GetError() = "" Then
            ExecOne = True
            Exit Function
        End If
        Err.Clear
        On Error GoTo 0
    End If
    If adodbMode <> "off" Then
        On Error Resume Next
        Err.Clear
        EnsureConn
        conn.Execute sql
        If Err.Number = 0 Then
            ExecOne = True
            Exit Function
        End If
        Err.Clear
        On Error GoTo 0
    End If
End Function

' CSV 成员判定/剔除（纯数字元素；InCsv 返回 1/0）
Function InCsv(ByVal csv, ByVal v)
    Dim p, a
    InCsv = 0
    If Trim(csv & "") = "" Then Exit Function
    a = Split(csv, ",")
    For p = 0 To UBound(a)
        If Trim(a(p)) = Trim(v & "") Then
            InCsv = 1
            Exit Function
        End If
    Next
End Function

Function RmCsv(ByVal csv, ByVal v)
    Dim p, a, out
    out = ""
    a = Split(csv, ",")
    For p = 0 To UBound(a)
        If Trim(a(p)) <> Trim(v & "") And Trim(a(p)) <> "" Then
            If out <> "" Then out = out & ","
            out = out & Trim(a(p))
        End If
    Next
    RmCsv = out
End Function

Dim role
role = Session("jb") & ""
If role <> "bj" And role <> "admin" Then
    Fail "只有编辑或管理员可以修改稿件信息"
End If
If Request.ServerVariables("REQUEST_METHOD") <> "POST" Then
    Fail "仅支持 POST 提交"
End If

Dim nRaw, n, k
nRaw = Trim(Request.Form("n") & "")
If nRaw = "" Or Not IsNumeric(nRaw) Then
    Fail "未指定要保存的行"
End If
n = CLng(nRaw)
If n < 1 Then
    Fail "未指定要保存的行"
End If
If n > 100 Then
    Fail "一次最多保存 100 篇"
End If

' —— 先取值并校验（任何一行非法即整体拒绝）——
Dim dIds(), dT(), dG(), dS(), dY(), dRM(), dRC()
Dim dHasT(), dHasG(), dHasS(), dHasY(), dHasRM(), dHasTG()
Dim dTT(), dTC()
ReDim dIds(n - 1)
ReDim dT(n - 1)
ReDim dG(n - 1)
ReDim dS(n - 1)
ReDim dY(n - 1)
ReDim dRM(n - 1)
ReDim dRC(n - 1)
ReDim dTT(n - 1)
ReDim dTC(n - 1)
ReDim dHasT(n - 1)
ReDim dHasG(n - 1)
ReDim dHasS(n - 1)
ReDim dHasY(n - 1)
ReDim dHasRM(n - 1)
ReDim dHasTG(n - 1)
Dim dIdRaw, vTmp, cParts, ci, cId, rsV
For k = 0 To n - 1
    dIdRaw = Trim(Request.Form("i" & k) & "")
    If dIdRaw = "" Or Len(dIdRaw) > 9 Or Not PureDigits(dIdRaw) Then
        Fail "第 " & (k + 1) & " 行缺少稿件标识，请刷新页面后重试"
    End If
    dIds(k) = CLng(dIdRaw)
    vTmp = Trim(Request.Form("t" & k) & "")
    dHasT(k) = False
    If vTmp <> "" Then
        If Len(vTmp) > 200 Then vTmp = Left(vTmp, 200)
        dT(k) = vTmp
        dHasT(k) = True
    End If
    vTmp = Trim(Request.Form("g" & k) & "")
    dHasG(k) = False
    If vTmp <> "" Then
        If Not IsDate(vTmp) Then
            Fail "第 " & (k + 1) & " 行播出时间格式无效（应为 yyyy-mm-dd）"
        End If
        dG(k) = Year(CDate(vTmp)) & "-" & Right("0" & Month(CDate(vTmp)), 2) & "-" & Right("0" & Day(CDate(vTmp)), 2)
        dHasG(k) = True
    End If
    vTmp = Trim(Request.Form("s" & k) & "")
    dHasS(k) = False
    If vTmp <> "" Then
        If vTmp <> "0" And vTmp <> "1" And vTmp <> "2" Then
            Fail "第 " & (k + 1) & " 行审稿状态取值无效"
        End If
        dS(k) = CLng(vTmp)
        dHasS(k) = True
    End If
    vTmp = Trim(Request.Form("y" & k) & "")
    dHasY(k) = False
    If vTmp <> "" Then
        If vTmp <> "0" And vTmp <> "1" Then
            Fail "第 " & (k + 1) & " 行稿件类型取值无效"
        End If
        dY(k) = CLng(vTmp)
        dHasY(k) = True
    End If
    ' 记者全量同步：rm（主，"0"=维持现主）+ rc（合作 CSV）；JS 成对提交。
    ' rm>0 须存在于 oauser；rc 各 uid 须存在，去重并剔除与 rm 相同者
    vTmp = Trim(Request.Form("rm" & k) & "")
    dHasRM(k) = False
    If vTmp <> "" Then
        If vTmp <> "0" Then
            If Len(vTmp) > 9 Or Not PureDigits(vTmp) Then
                Fail "第 " & (k + 1) & " 行主记者标识无效"
            End If
            dRM(k) = CLng(vTmp)
            Set rsV = Nothing
            If g3Ready Then Set rsV = g3.Query("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & dRM(k))
            If IsEmpty(rsV) Then
                If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & dRM(k))
            End If
            If IsEmpty(rsV) Then
                Fail "当前无可用数据库通路，请稍后重试"
            End If
            If CLng("0" & (rsV("cnt") & "")) = 0 Then
                rsV.Close
                Set rsV = Nothing
                Fail "第 " & (k + 1) & " 行所选主记者不存在"
            End If
            rsV.Close
            Set rsV = Nothing
        Else
            dRM(k) = 0
        End If
        dRC(k) = ""
        cParts = Split(Trim(Request.Form("rc" & k) & ""), ",")
        For ci = 0 To UBound(cParts)
            cId = Trim(cParts(ci))
            If cId <> "" Then
                If Len(cId) > 9 Or Not PureDigits(cId) Then
                    Fail "第 " & (k + 1) & " 行合作记者标识无效"
                End If
                If InCsv(dRC(k), cId) = 0 Then
                    If dRC(k) <> "" Then dRC(k) = dRC(k) & ","
                    dRC(k) = dRC(k) & CLng(cId)
                End If
            End If
        Next
        If InCsv(dRC(k), dRM(k) & "") = 1 Then dRC(k) = RmCsv(dRC(k), dRM(k) & "")
        ' rc 各 uid 必须存在（逐个 COUNT，合作名单通常 ≤3）
        cParts = Split(dRC(k), ",")
        For ci = 0 To UBound(cParts)
            cId = Trim(cParts(ci))
            If cId <> "" Then
                Set rsV = Nothing
                If g3Ready Then Set rsV = g3.Query("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & CLng(cId))
                If IsEmpty(rsV) Then
                    If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & CLng(cId))
                End If
                If IsEmpty(rsV) Then
                    Fail "当前无可用数据库通路，请稍后重试"
                End If
                If CLng("0" & (rsV("cnt") & "")) = 0 Then
                    rsV.Close
                    Set rsV = Nothing
                    Fail "第 " & (k + 1) & " 行所选合作记者不存在"
                End If
                rsV.Close
                Set rsV = Nothing
            End If
        Next
        dHasRM(k) = True
    End If
    ' 标签替换：tt（类型，0=清除）/ tc（专栏 CSV，空=清除）；任一出现即双维全量替换
    vTmp = Trim(Request.Form("tt" & k) & "")
    dHasTG(k) = False
    If vTmp <> "" Then
        If Len(vTmp) > 9 Or Not PureDigits(vTmp) Then
            Fail "第 " & (k + 1) & " 行类型标签标识无效"
        End If
        dTT(k) = CLng(vTmp)
        dHasTG(k) = True
    End If
    vTmp = Trim(Request.Form("tc" & k) & "")
    If vTmp <> "" Then dHasTG(k) = True
    If dHasTG(k) Then
        If Not TagKindReady() Then
            Fail "标签分类尚未就绪，暂不能调整标签，请稍后重试"
        End If
        dTC(k) = ""
        If vTmp <> "" Then
            cParts = Split(vTmp, ",")
            For ci = 0 To UBound(cParts)
                cId = Trim(cParts(ci))
                If cId = "" Or Len(cId) > 9 Or Not PureDigits(cId) Then
                    Fail "第 " & (k + 1) & " 行专栏标签标识无效"
                End If
                Set rsV = Nothing
                If g3Ready Then Set rsV = g3.Query("SELECT COUNT(*) AS cnt FROM tags WHERE id=" & CLng(cId) & " AND kind=3")
                If IsEmpty(rsV) Then
                    If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE id=" & CLng(cId) & " AND kind=3")
                End If
                If IsEmpty(rsV) Then
                    Fail "当前无可用数据库通路，请稍后重试"
                End If
                If CLng("0" & (rsV("cnt") & "")) = 0 Then
                    rsV.Close
                    Set rsV = Nothing
                    Fail "第 " & (k + 1) & " 行所含专栏标签不存在或分类不符"
                End If
                rsV.Close
                Set rsV = Nothing
                If dTC(k) <> "" Then dTC(k) = dTC(k) & ","
                dTC(k) = dTC(k) & CLng(cId)
            Next
        End If
        ' 类型标签（tt>0 必须存在且 kind=2；0=清除）
        If dTT(k) > 0 Then
            Set rsV = Nothing
            If g3Ready Then Set rsV = g3.Query("SELECT COUNT(*) AS cnt FROM tags WHERE id=" & dTT(k) & " AND kind=2")
            If IsEmpty(rsV) Then
                If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT COUNT(*) AS cnt FROM tags WHERE id=" & dTT(k) & " AND kind=2")
            End If
            If IsEmpty(rsV) Then
                Fail "当前无可用数据库通路，请稍后重试"
            End If
            If CLng("0" & (rsV("cnt") & "")) = 0 Then
                rsV.Close
                Set rsV = Nothing
                Fail "第 " & (k + 1) & " 行所选类型标签不存在或分类不符"
            End If
            rsV.Close
            Set rsV = Nothing
        End If
    End If
    If (Not dHasT(k)) And (Not dHasG(k)) And (Not dHasS(k)) And (Not dHasY(k)) _
       And (Not dHasRM(k)) And (Not dHasTG(k)) Then
        Fail "第 " & (k + 1) & " 行没有可更新的字段"
    End If
Next

' —— 批量执行（值全白名单化 → 字面 SQL 两路一致；行内任一操作失败记该行失败，
'      稿件可能已被删除——个别行缺失不整体失败，按实存数回报）——
Dim savedCnt, failCnt, setSql, strSql, rowOk
Dim finMain, curB, wantB, delB, oldMain
savedCnt = 0
failCnt = 0
For k = 0 To n - 1
    rowOk = True
    ' ① 基础元数据（标题/播出时间/状态/类型）
    setSql = ""
    If dHasT(k) Then setSql = "DocTitle='" & SqlStr(dT(k)) & "'"
    If dHasG(k) Then
        If setSql <> "" Then setSql = setSql & ", "
        setSql = setSql & "gjdata='" & dG(k) & " 00:00:00'"
    End If
    If dHasS(k) Then
        If setSql <> "" Then setSql = setSql & ", "
        setSql = setSql & "status=" & dS(k)
    End If
    If dHasY(k) Then
        If setSql <> "" Then setSql = setSql & ", "
        setSql = setSql & "type=" & dY(k)
    End If
    If setSql <> "" Then
        If Not ExecOne("UPDATE doc SET " & setSql & " WHERE id=" & dIds(k)) Then rowOk = False
    End If
    ' ② 记者全量同步（rm/rc）：主更新 + 绑定集合同步——新主 upsert；原主绑定
    '      永远保留（用稿分不丢，改派后自然变为合作）；合作按 rc 增删（已有不动，
    '      分数保留）；绑定表未就绪时仅改 doc.Reporter
    If dHasRM(k) Then
        ' 原主记者先读（保护其绑定——用稿分不丢）；rm=0 时它同时是终态主
        oldMain = ""
        Set rsV = Nothing
        If g3Ready Then Set rsV = g3.Query("SELECT Reporter FROM doc WHERE id=" & dIds(k))
        If IsEmpty(rsV) Then
            If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT Reporter FROM doc WHERE id=" & dIds(k))
        End If
        If IsEmpty(rsV) Then
            rowOk = False
        End If
        If rowOk Then
            If rsV.EOF Then
                rowOk = False
            Else
                oldMain = Trim(rsV("Reporter") & "")
            End If
            rsV.Close
            Set rsV = Nothing
        End If
        If dRM(k) > 0 And rowOk Then
            If Not ExecOne("UPDATE doc SET Reporter=" & dRM(k) & " WHERE id=" & dIds(k)) Then rowOk = False
        End If
        If rowOk And ScoreReady() Then
            ' 终态主：rm>0 取 rm，否则维持原主
            finMain = ""
            If dRM(k) > 0 Then
                finMain = dRM(k) & ""
            Else
                finMain = oldMain
            End If
            If rowOk Then
                ' 读当前绑定全集（含主记者）
                curB = ""
                Set rsV = Nothing
                If g3Ready Then Set rsV = g3.Query("SELECT user_id FROM doc_reporters WHERE doc_id=" & dIds(k) & " ORDER BY user_id")
                If IsEmpty(rsV) Then
                    If adodbMode <> "off" Then Set rsV = conn.Execute("SELECT user_id FROM doc_reporters WHERE doc_id=" & dIds(k) & " ORDER BY user_id")
                End If
                If IsEmpty(rsV) Then
                    rowOk = False
                End If
                If rowOk Then
                    Do While Not rsV.EOF
                        If curB <> "" Then curB = curB & ","
                        curB = curB & CLng("0" & (rsV("user_id") & ""))
                        rsV.MoveNext
                    Loop
                    rsV.Close
                    Set rsV = Nothing
                    ' 终态绑定集 = 终态主 + rc 合作 + 原主（保护）
                    wantB = dRC(k)
                    If finMain <> "" And InCsv(wantB, finMain) = 0 Then
                        If wantB <> "" Then wantB = wantB & ","
                        wantB = wantB & finMain
                    End If
                    If oldMain <> "" And InCsv(wantB, oldMain) = 0 Then
                        If wantB <> "" Then wantB = wantB & ","
                        wantB = wantB & oldMain
                    End If
                    ' 删除：现有绑定中不在终态集者
                    delB = ""
                    cParts = Split(curB, ",")
                    For ci = 0 To UBound(cParts)
                        cId = Trim(cParts(ci))
                        If cId <> "" And InCsv(wantB, cId) = 0 Then
                            If delB <> "" Then delB = delB & ","
                            delB = delB & cId
                        End If
                    Next
                    If delB <> "" Then
                        If Not ExecOne("DELETE FROM doc_reporters WHERE doc_id=" & dIds(k) & " AND user_id IN (" & delB & ")") Then rowOk = False
                    End If
                    ' 新增：终态集中尚无绑定者（不加 score 列 → NULL，与 savedoc 一致）
                    If rowOk Then
                        cParts = Split(wantB, ",")
                        For ci = 0 To UBound(cParts)
                            cId = Trim(cParts(ci))
                            If cId <> "" And InCsv(curB, cId) = 0 Then
                                If Not ExecOne("INSERT INTO doc_reporters (doc_id, user_id) VALUES (" & dIds(k) & ", " & CLng(cId) & ")") Then rowOk = False
                            End If
                        Next
                    End If
                End If
            End If
        End If
    End If
    ' ③ 标签双维全量替换（先清后插；kind 删除走多表 DELETE——已实证可用）
    If dHasTG(k) Then
        If Not ExecOne("DELETE dt FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2 WHERE dt.doc_id=" & dIds(k)) Then rowOk = False
        If rowOk And dTT(k) > 0 Then
            If Not ExecOne("INSERT INTO doc_tags (doc_id, tags_id) VALUES (" & dIds(k) & ", " & dTT(k) & ")") Then rowOk = False
        End If
        If rowOk Then
            If Not ExecOne("DELETE dt FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 3 WHERE dt.doc_id=" & dIds(k)) Then rowOk = False
        End If
        If rowOk And dTC(k) <> "" Then
            cParts = Split(dTC(k), ",")
            For ci = 0 To UBound(cParts)
                If rowOk Then
                    If Not ExecOne("INSERT INTO doc_tags (doc_id, tags_id) VALUES (" & dIds(k) & ", " & CLng(cParts(ci)) & ")") Then rowOk = False
                End If
            Next
        End If
    End If
    If rowOk Then
        savedCnt = savedCnt + 1
    Else
        failCnt = failCnt + 1
    End If
Next

CloseConn
Set conn = Nothing
If savedCnt = 0 Then
    Response.Write "{""ok"":false,""msg"":""保存未成功（稿件可能已被删除或库暂时不可用），请刷新页面重试""}"
    Response.End
End If
Response.Write "{""ok"":true,""saved"":" & savedCnt & ",""fail"":" & failCnt & "}"
%>