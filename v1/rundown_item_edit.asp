<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_item_edit.asp — 串联单打印页快速编辑的批量回写端点（Ajax，POST 表单）
'
' 入参（form-urlencoded，fetch FormData）：
'   rd      —— 串联单 id（>0，行级 WHERE rundown_id=rd 双保险，防跨单改写）
'   n       —— 行数（≤200）
'   i<k>    —— 条目 id；c/t/r/d/s/m<k> —— colname/title/reporter/duration/source/remark
' 语义：与编排页 saveall 同口径 —— title 空兜底「（未命名）」、时长经 RnDurNorm
' 归一为 m:ss、colname 经 RnColRegister 登记；仅更新本单条目的元数据快照，
' 不触碰 doc 表任何字段（快照语义：后续改动不影响已出单）。
' 权限：编辑（bj）/管理员（admin）。返回 JSON {ok,saved,fail}/{ok:false,msg}。
' 【引擎规避】禁单行 If/Then/Else 双分支；SQL 短语句分段；不读 DATETIME 列。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

' —— 统一错误出口（关连接 → JSON → 终止）——
Sub Fail(ByVal m)
    RnRelease
    Response.Write "{""ok"":false,""msg"":" & JStr(m) & "}"
    Response.End
End Sub

' —— JSON 字符串序列化（与 docexport/doctag 同款）——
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

' —— 纯数字扫描（同 docexport 口径，兼作溢出防护）——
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

Dim role
role = Session("jb") & ""
If role <> "bj" And role <> "admin" Then
    Fail "只有编辑或管理员可以修改串联单条目"
End If
If Request.ServerVariables("REQUEST_METHOD") <> "POST" Then
    Fail "仅支持 POST 提交"
End If
If Not RnReady() Then
    Fail "串联单数据层尚未就绪，请稍后重试"
End If

Dim rdId
rdId = RnValLng(Request.Form("rd"))
If rdId <= 0 Then
    Fail "未指定串联单"
End If
Dim rsChk
Set rsChk = RnQ("SELECT id FROM rundown WHERE id=" & rdId)
If IsEmpty(rsChk) Then
    Fail "串联单不存在或已被删除"
End If
If rsChk.EOF Then
    rsChk.Close
    Set rsChk = Nothing
    Fail "串联单不存在或已被删除"
End If
rsChk.Close
Set rsChk = Nothing

Dim nRaw, n, k, itId
nRaw = Trim(Request.Form("n") & "")
If nRaw = "" Or Not IsNumeric(nRaw) Then
    Fail "未指定要保存的行"
End If
n = CLng(nRaw)
If n < 1 Then
    Fail "未指定要保存的行"
End If
If n > 200 Then
    Fail "一次最多保存 200 条"
End If

' —— 先取值并归一（任何一行非法即整体拒绝，绝不提交半截保存）——
Dim itIds(), vCols(), vTits(), vReps(), vDurs(), vSrcs(), vRems()
ReDim itIds(n - 1)
ReDim vCols(n - 1)
ReDim vTits(n - 1)
ReDim vReps(n - 1)
ReDim vDurs(n - 1)
ReDim vSrcs(n - 1)
ReDim vRems(n - 1)
For k = 0 To n - 1
    itId = RnValLng(Request.Form("i" & k))
    If itId <= 0 Then
        Fail "第 " & (k + 1) & " 行缺少条目标识，请刷新页面后重试"
    End If
    itIds(k) = itId
    vCols(k) = Trim(Request.Form("c" & k) & "")
    If Len(vCols(k)) > 50 Then vCols(k) = Left(vCols(k), 50)
    vTits(k) = Trim(Request.Form("t" & k) & "")
    If vTits(k) = "" Then vTits(k) = "（未命名）"
    If Len(vTits(k)) > 200 Then vTits(k) = Left(vTits(k), 200)
    vReps(k) = Trim(Request.Form("r" & k) & "")
    If Len(vReps(k)) > 100 Then vReps(k) = Left(vReps(k), 100)
    vDurs(k) = RnDurNorm(Trim(Request.Form("d" & k) & ""))
    If Len(vDurs(k)) > 20 Then vDurs(k) = Left(vDurs(k), 20)
    vSrcs(k) = Trim(Request.Form("s" & k) & "")
    If Len(vSrcs(k)) > 100 Then vSrcs(k) = Left(vSrcs(k), 100)
    vRems(k) = Trim(Request.Form("m" & k) & "")
    If Len(vRems(k)) > 255 Then vRems(k) = Left(vRems(k), 255)
    RnColRegister vCols(k)
Next

' —— 批量更新（g3 事务优先：任一行失败整体回滚；g3 不可用逐行 RnWrite 回退）——
Dim useTx, txW, saveFail, savedCnt, strSql
useTx = False
saveFail = False
savedCnt = 0
If g3Ready Then
    On Error Resume Next
    Err.Clear
    Set txW = g3.Begin()
    If Not IsEmpty(txW) Then useTx = True
    Err.Clear
    On Error GoTo 0
End If
If useTx Then
    On Error Resume Next
    For k = 0 To n - 1
        txW.Exec "UPDATE rundown_item SET colname=?, title=?, reporter=?, duration=?, source=?, remark=?" & _
                 " WHERE id=? AND rundown_id=?", vCols(k), vTits(k), vReps(k), vDurs(k), vSrcs(k), vRems(k), itIds(k), rdId
        If Err.Number <> 0 Then
            Err.Clear
            saveFail = True
        End If
    Next
    If saveFail Then
        Err.Clear
        txW.Rollback
    Else
        txW.Commit
        savedCnt = n
    End If
    Set txW = Nothing
    Err.Clear
    On Error GoTo 0
Else
    For k = 0 To n - 1
        strSql = "UPDATE rundown_item SET colname='" & RnSqlStr(vCols(k)) & "', title='" & RnSqlStr(vTits(k))
        strSql = strSql & "', reporter='" & RnSqlStr(vReps(k)) & "', duration='" & RnSqlStr(vDurs(k))
        strSql = strSql & "', source='" & RnSqlStr(vSrcs(k)) & "', remark='" & RnSqlStr(vRems(k))
        strSql = strSql & "' WHERE id=" & itIds(k) & " AND rundown_id=" & rdId
        If RnWrite(strSql) Then
            savedCnt = savedCnt + 1
        End If
    Next
End If
RnWrite "UPDATE rundown SET mod_time=NOW() WHERE id=" & rdId
RnRelease

If savedCnt < n Then
    Response.Write "{""ok"":false,""msg"":""部分条目未保存成功（应存 " & n & " 条、实存 " & savedCnt & " 条），请刷新页面重试""}"
    Response.End
End If
Response.Write "{""ok"":true,""saved"":" & savedCnt & ",""fail"":0}"
%>