<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' savedocscore.asp — 集中计分页的批量保存（仅编辑/管理员）
' 表单约定：m = 所属月份（回跳用）；pairs = 「docId_userId」对清单（跨平台：
' 规避 Form.Key 枚举）；s_<docId>_<userId> = 该记者该稿得分（十分制 0~10
' 可一位小数；空串=未打分写 NULL）
' 安全：全部参数整数化/范围校验；仅 UPDATE score 单列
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

Dim m, dTmp, k, pairs, pArr, pairParts, docId, uidX, v, dsNum, dsOk
If scoreOk Then
    m = Trim(Request.Form("m") & "")
    If m = "" Or Not IsDate(m & "-01") Then
        m = Year(Now()) & "-" & Right("0" & Month(Now()), 2)
    Else
        dTmp = CDate(m & "-01")
        m = Year(dTmp) & "-" & Right("0" & Month(dTmp), 2)
    End If

    pairs = Trim(Request.Form("pairs") & "")
    If pairs <> "" Then
        pArr = Split(pairs, ",")
        For k = 0 To UBound(pArr)
            pairParts = Split(pArr(k), "_")
            If UBound(pairParts) = 1 Then
                If IsNumeric(pairParts(0)) And IsNumeric(pairParts(1)) Then
                    docId = CLng(pairParts(0))
                    uidX = CLng(pairParts(1))
                    If docId > 0 And uidX > 0 Then
                        v = Trim(Request.Form("s_" & docId & "_" & uidX) & "")
                        dsOk = False
                        If v <> "" And IsNumeric(v) Then
                            dsNum = CDbl(v)
                            If dsNum >= 0 And dsNum <= 10 Then
                                If dsNum = Int(dsNum) Or dsNum * 10 = Int(dsNum * 10) Then
                                    v = CStr(dsNum)
                                    dsOk = True
                                End If
                            End If
                        End If
                        If dsOk Then
                            conn.Execute "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (" & _
                                         docId & ", " & uidX & ", " & v & ")" & _
                                         " ON DUPLICATE KEY UPDATE score = " & v
                        Else
                            conn.Execute "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (" & _
                                         docId & ", " & uidX & ", NULL)" & _
                                         " ON DUPLICATE KEY UPDATE user_id = user_id"
                        End If
                        If Err.Number <> 0 Then Err.Clear
                    End If
                End If
            End If
        Next
    End If
End If

conn.Close
Set conn = Nothing
Response.Redirect "docscore.asp?m=" & m & "&saved=1"
%>
