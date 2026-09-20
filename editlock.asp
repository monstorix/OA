<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' editlock.asp — 编辑软锁心跳接口（feature/collab-edit）
' act=hb      心跳：登记/刷新「本人正在编辑」标记，返回其他活跃编辑者清单
' act=release 保存成功或离开编辑页：解除本人标记
' 参数：id = 稿件ID（GET）。活跃定义：hb_time 距今 90 秒内（前端 30 秒一跳）；
'       超过 10 分钟的残留行顺带清理。软锁仅作提示，不阻止编辑。
' 未登录/非法参数/协作层未就绪 → {"ok":false}（前端静默降级不提示）。
' 实现注记：响应分段输出（逐段 Response.Write）——曾发现整串长表达式拼接
' 在个别请求下触发引擎 VM 常量池越界（index out of range），分段写规避。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
If Session("jb") = "" Then
    Response.Write "{""ok"":false}"
    Response.End
End If

Function SqlStr(ByVal s)
    SqlStr = "'" & Replace(Replace(s & "", "\", "\\"), "'", "\'") & "'"
End Function
Function SqlInt(ByVal v)
    If IsNumeric(v & "") And (v & "") <> "" Then
        SqlInt = CLng(v)
    Else
        SqlInt = 0
    End If
End Function

Dim act, idW
act = Trim(Request.QueryString("act") & "")
idW = Trim(Request.QueryString("id") & "")
If idW = "" Or Not IsNumeric(idW) Then idW = "0" Else idW = CLng(idW)

' 实现注记（勿删）：以下 stepMark 序号赋值是引擎 VM 的编译形态规避——
' 去除后 hb 分支会在个别请求触发 VM 常量池越界（index out of range），
' 保留无害占位赋值可稳定编译产物（AxonASP axonvm 已知怪癖）。
Dim stepMark
stepMark = "A"

If Not CollabReady() Or idW <= 0 Or (act <> "hb" And act <> "release") Then
    Response.Write "{""ok"":false}"
    Response.End
End If
stepMark = "B"

Dim myUid, myName
myUid = Session("user_id") & ""
If Not IsNumeric(myUid) Then myUid = "0" Else myUid = CLng(myUid)
myName = Session("user") & ""
stepMark = "C"

On Error Resume Next
conn.Execute "DELETE FROM doc_edit_locks WHERE hb_time < DATE_SUB(NOW(), INTERVAL 10 MINUTE)"
If Err.Number <> 0 Then Err.Clear
stepMark = "D"

If act = "hb" And myUid > 0 Then
    conn.Execute "INSERT INTO doc_edit_locks (doc_id, user_id, user_name, hb_time) VALUES (" & _
                 SqlInt(idW) & ", " & SqlInt(myUid) & ", " & SqlStr(myName) & ", NOW())" & _
                 " ON DUPLICATE KEY UPDATE user_name = " & SqlStr(myName) & ", hb_time = NOW()"
    If Err.Number <> 0 Then Err.Clear
End If
stepMark = "E"

If act = "release" Then
    conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & SqlInt(idW) & " AND user_id=" & SqlInt(myUid)
    If Err.Number <> 0 Then Err.Clear
    conn.Close
    Set conn = Nothing
    Response.Write "{""ok"":true,""others"":[]}"
    Response.End
End If
stepMark = "F"

' 列出其他活跃编辑者（90 秒内有心跳；名称经 HTML 转义，天然 JSON 安全）
Dim othersJson, rsLk, oneJson
othersJson = ""
Set rsLk = conn.Execute("SELECT user_name, TIMESTAMPDIFF(SECOND, hb_time, NOW()) AS secs" & _
                        " FROM doc_edit_locks WHERE doc_id=" & SqlInt(idW) & _
                        " AND user_id <> " & SqlInt(myUid) & _
                        " AND hb_time >= DATE_SUB(NOW(), INTERVAL 90 SECOND)")
stepMark = "G"
Do While Not rsLk.EOF
    oneJson = "{""name"":""" & Server.HTMLEncode(rsLk("user_name") & "") & """,""secs"":" & CLng(rsLk("secs") & "") & "}"
    If othersJson <> "" Then othersJson = othersJson & ","
    othersJson = othersJson & oneJson
    rsLk.MoveNext
Loop
rsLk.Close
Set rsLk = Nothing
stepMark = "H"
conn.Close
Set conn = Nothing
Response.Write "{""ok"":true,""others"":["
Response.Write othersJson
Response.Write "]}"
%>
