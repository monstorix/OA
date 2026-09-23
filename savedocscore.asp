<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' savedocscore.asp — 集中计分页的批量保存（仅编辑/管理员）
' 计分规章：每条稿件有一个统一总分（站点设置 site.score_total，默认 8，
'           管理中心可改），由编辑在主记与合作记者间分配——各记者得分为
'           0~总分的整数，且【非空得分合计 = 总分】；全部留空 = 清空该稿计分。
'           参与记者超过三名的综合报道不计分：整稿拒绝保存。
' 表单约定：m = 所属月份（回跳用）；pairs = 「docId_userId」对清单（跨平台：
'           规避 Form.Key 枚举）；s_<docId>_<userId> = 该记者分配得分。
' 安全与效率：doc/user 参数整数化；绑定清单一条 IN 查询预取（不逐对查询）；
'   仅接受绑定表内记者的配对（防伪造配对写入）；仅 UPDATE score 单列；
'   校验失败的稿整稿跳过（不产生半截分配），跳过数经 warn 回传提示
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=review"
    Response.End
End If

' doc_reporters 自适应（补建失败时无法计分，直接回跳）
Dim scoreOk
scoreOk = ScoreReady()

Dim m, dTmp, warnMsg
If scoreOk Then
    m = Trim(Request.Form("m") & "")
    If m = "" Or Not IsDate(m & "-01") Then
        m = Year(Now()) & "-" & Right("0" & Month(Now()), 2)
    Else
        dTmp = CDate(m & "-01")
        m = Year(dTmp) & "-" & Right("0" & Month(dTmp), 2)
    End If

    Dim totalScore
    totalScore = ScoreTotal()

    ' —— 1. 解析配对与得分：posted(docId) → Dictionary(uid → 得分文本) ——
    Dim pairs, pArr, pairParts, docId, uidX, v, k1
    Dim postedDocs, tmpDict
    Set postedDocs = Server.CreateObject("Scripting.Dictionary")
    pairs = Trim(Request.Form("pairs") & "")
    If pairs <> "" Then
        pArr = Split(pairs, ",")
        For Each k1 In pArr
            pairParts = Split(k1, "_")
            If UBound(pairParts) = 1 Then
                If IsNumeric(pairParts(0)) And IsNumeric(pairParts(1)) Then
                    docId = CLng(pairParts(0))
                    uidX = CLng(pairParts(1))
                    If docId > 0 And uidX > 0 Then
                        If Not postedDocs.Exists(docId) Then
                            Set tmpDict = Server.CreateObject("Scripting.Dictionary")
                            Set postedDocs(docId) = tmpDict
                        End If
                        v = Trim(Request.Form("s_" & docId & "_" & uidX) & "")
                        If Not postedDocs(docId).Exists(uidX) Then
                            postedDocs(docId)(uidX) = v
                        End If
                    End If
                End If
            End If
        Next
    End If

    ' —— 2. 绑定清单预取：bindCnt(docId)=参与人数，bindUid(docId)→uid 集合 ——
    Dim idList, firstPair, bindCnt, bindUid, docKey
    idList = ""
    firstPair = True
    For Each docKey In postedDocs.Keys
        If Not firstPair Then idList = idList & ","
        idList = idList & docKey
        firstPair = False
    Next

    Dim skipped, savedOk
    skipped = 0
    savedOk = 0
    If idList <> "" Then
        Set bindCnt = Server.CreateObject("Scripting.Dictionary")
        Set bindUid = Server.CreateObject("Scripting.Dictionary")
        Dim rsBind, bId, bUid
        ' 绑定预取走 G3DB（g3conn.asp），失败回退 ADODB（两路输出一致）
        Set rsBind = Nothing
        If g3Ready Then Set rsBind = g3.Query("SELECT doc_id, user_id FROM doc_reporters WHERE doc_id IN (" & idList & ")")
        ' Not g3Ready 前置：g3Ready=False 时 rsBind 为 Nothing 而 IsEmpty(Nothing)=False
        ' （2026-09-24 探针实证），必须显式进回退，否则预取直接 crash
        If Not g3Ready Or IsEmpty(rsBind) Then Set rsBind = conn.Execute("SELECT doc_id, user_id FROM doc_reporters WHERE doc_id IN (" & idList & ")")
        Do While Not rsBind.EOF
            bId = CLng(rsBind("doc_id"))
            bUid = CLng(rsBind("user_id"))
            If Not bindCnt.Exists(bId) Then
                bindCnt(bId) = 0
                Set bindUid(bId) = Server.CreateObject("Scripting.Dictionary")
            End If
            bindCnt(bId) = bindCnt(bId) + 1
            bindUid(bId)(bUid) = True
            rsBind.MoveNext
        Loop
        rsBind.Close
        Set rsBind = Nothing

        ' —— 3. 逐稿校验 + 写入（校验不过整稿跳过，绝不写半截分配）——
        Dim uidV, filled, sumV, docOk, badReason
        For Each docKey In postedDocs.Keys
            badReason = ""
            If Not bindCnt.Exists(docKey) Then
                skipped = skipped + 1   ' 无绑定（未绑定记者的稿件不可计分）
            ElseIf bindCnt(docKey) > 3 Then
                skipped = skipped + 1   ' 综合报道（>3 名记者）不计分
            Else
                filled = 0
                sumV = 0
                docOk = True
                For Each uidV In postedDocs(docKey).Keys
                    If Not bindUid(docKey).Exists(uidV) Then
                        ' 配对不在绑定表内：忽略该对（防伪造），不影响整稿
                        postedDocs(docKey)(uidV) = "#skip"
                    Else
                        v = postedDocs(docKey)(uidV)
                        If v <> "" Then
                            filled = filled + 1
                            If Not IsNumeric(v) Then
                                docOk = False : badReason = "得分非数字"
                                Exit For
                            End If
                            If CDbl(v) <> Int(CDbl(v)) Or CDbl(v) < 0 Or CDbl(v) > totalScore Then
                                docOk = False : badReason = "得分须为 0~" & totalScore & " 的整数"
                                Exit For
                            End If
                            sumV = sumV + CLng(CDbl(v))
                        End If
                    End If
                Next
                If docOk And filled > 0 And sumV <> totalScore Then
                    docOk = False : badReason = "分配合计 " & sumV & " ≠ 总分 " & totalScore
                End If

                If Not docOk Then
                    skipped = skipped + 1
                Else
                    ' 【G3DB 迁移】写入整批入同一事务——计分批次原子化；单条
                    ' UPSERT 失败仍按原语义容错续写（MySQL 语句级失败不中断事务），
                    ' G3DB 不可用回退 ADODB 逐条（原行为）
                    Dim txS, txOpened
                    txOpened = False
                    If g3Ready Then
                        Set txS = g3.Begin()
                        If Not IsEmpty(txS) Then txOpened = True
                        If Err.Number <> 0 Then Err.Clear
                    End If
                    For Each uidV In postedDocs(docKey).Keys
                        v = postedDocs(docKey)(uidV)
                        If v = "#skip" Then
                            ' 非绑定配对：不写入
                        ElseIf v = "" Then
                            ' 空得分 = 清除该记者计分：ON DUPLICATE 显式置 NULL
                            ' （旧实现 UPDATE user_id = user_id 对已存在行不重置分数，
                            '  与「全部留空 = 清空该稿计分」的设计不符——09-24 修复；
                            '  未触碰的稿件因输入框预填现值而原值重提，不受影响）
                            If txOpened Then
                                txS.Exec "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (?, ?, NULL)" & _
                                         " ON DUPLICATE KEY UPDATE score = NULL", docKey, uidV
                            Else
                                conn.Execute "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (" & _
                                             docKey & ", " & uidV & ", NULL)" & _
                                             " ON DUPLICATE KEY UPDATE score = NULL"
                            End If
                        Else
                            If txOpened Then
                                txS.Exec "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (?, ?, ?)" & _
                                         " ON DUPLICATE KEY UPDATE score = ?", docKey, uidV, CLng(CDbl(v)), CLng(CDbl(v))
                            Else
                                conn.Execute "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (" & _
                                             docKey & ", " & uidV & ", " & CLng(CDbl(v)) & ")" & _
                                             " ON DUPLICATE KEY UPDATE score = " & CLng(CDbl(v))
                            End If
                        End If
                        If Err.Number <> 0 Then Err.Clear
                    Next
                    If txOpened Then
                        If Err.Number <> 0 Then
                            Err.Clear
                            txS.Rollback
                        Else
                            txS.Commit
                        End If
                        Set txS = Nothing
                    End If
                    savedOk = savedOk + 1
                End If
            End If
        Next
    End If
    If skipped > 0 Then
        warnMsg = Server.URLEncode(skipped & " 稿跳过：综合报道（超三名记者）不计分，或分配未通过校验")
    End If
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
If warnMsg <> "" Then
    Response.Redirect "docscore.asp?m=" & m & "&saved=1&warn=" & warnMsg
Else
    Response.Redirect "docscore.asp?m=" & m & "&saved=1"
End If
%>
