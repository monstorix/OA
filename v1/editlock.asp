<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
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
' （2.3.22 复盘：原 stepMark A-H 编译形态占位赋值已移除——该 VM 越界缺陷
'   在新引擎压测下未复现，占位不再需要；若旧版引擎回退需重新加回。）
Response.ContentType = "application/json"
Response.Charset = "utf-8"
' 【防缓存强制化】GET 探针禁缓存：生产 nginx/Linux 链路 Expires=-1 被折算为未来
' 8 小时（详见 keepalive.asp 头注）——心跳响应若被缓存，软锁清单与保活同时失效
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1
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
' 【引擎规避 2.3.22】单行 If/Then/Else 在页面脚本级同样会损坏编译器块栈，改块状
If idW = "" Or Not IsNumeric(idW) Then
    idW = "0"
Else
    idW = CLng(idW)
End If

If Not CollabReady() Or idW <= 0 Or (act <> "hb" And act <> "release") Then
    Response.Write "{""ok"":false}"
    Response.End
End If

Dim myUid, myName
myUid = Session("user_id") & ""
If Not IsNumeric(myUid) Then
    myUid = "0"
Else
    myUid = CLng(myUid)
End If
myName = Session("user") & ""

On Error Resume Next
' 【G3DB 迁移】心跳三写一读全部参数化（30 秒一跳的编辑热路径）；G3DB 不可用
' 回退 ADODB 拼接（原行为）。响应保持分段输出（VM 常量池规避，见头注）
If g3Ready Then
    g3.Exec "DELETE FROM doc_edit_locks WHERE hb_time < DATE_SUB(NOW(), INTERVAL 10 MINUTE)"
    If Err.Number <> 0 Then Err.Clear

    If act = "hb" And myUid > 0 Then
        g3.Exec "INSERT INTO doc_edit_locks (doc_id, user_id, user_name, hb_time) VALUES (?, ?, ?, NOW())" & _
                " ON DUPLICATE KEY UPDATE user_name = ?, hb_time = NOW()", idW, myUid, myName, myName
        If Err.Number <> 0 Then Err.Clear
    End If

    If act = "release" Then
        g3.Exec "DELETE FROM doc_edit_locks WHERE doc_id=? AND user_id=?", idW, myUid
        If Err.Number <> 0 Then Err.Clear
        g3.Close
        Set g3 = Nothing
        conn.Close
        Set conn = Nothing
        Response.Write "{""ok"":true,""others"":[]}"
        Response.End
    End If

    Dim othersJson, rsLk, oneJson
    othersJson = ""
    Set rsLk = g3.Query("SELECT user_name, TIMESTAMPDIFF(SECOND, hb_time, NOW()) AS secs" & _
                        " FROM doc_edit_locks WHERE doc_id = ?" & _
                        " AND user_id <> ?" & _
                        " AND hb_time >= DATE_SUB(NOW(), INTERVAL 90 SECOND)", idW, myUid)
    If Not IsEmpty(rsLk) Then
        Do While Not rsLk.EOF
            oneJson = "{""name"":""" & Server.HTMLEncode(rsLk("user_name") & "") & """,""secs"":" & CLng(rsLk("secs") & "") & "}"
            If othersJson <> "" Then othersJson = othersJson & ","
            othersJson = othersJson & oneJson
            rsLk.MoveNext
        Loop
        rsLk.Close
        Set rsLk = Nothing
    End If
    Err.Clear
Else
    conn.Execute "DELETE FROM doc_edit_locks WHERE hb_time < DATE_SUB(NOW(), INTERVAL 10 MINUTE)"
    If Err.Number <> 0 Then Err.Clear

    If act = "hb" And myUid > 0 Then
        conn.Execute "INSERT INTO doc_edit_locks (doc_id, user_id, user_name, hb_time) VALUES (" & _
                     SqlInt(idW) & ", " & SqlInt(myUid) & ", " & SqlStr(myName) & ", NOW())" & _
                     " ON DUPLICATE KEY UPDATE user_name = " & SqlStr(myName) & ", hb_time = NOW()"
        If Err.Number <> 0 Then Err.Clear
    End If

    If act = "release" Then
        conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & SqlInt(idW) & " AND user_id=" & SqlInt(myUid)
        If Err.Number <> 0 Then Err.Clear
        conn.Close
        Set conn = Nothing
        Response.Write "{""ok"":true,""others"":[]}"
        Response.End
    End If

    othersJson = ""
    Set rsLk = conn.Execute("SELECT user_name, TIMESTAMPDIFF(SECOND, hb_time, NOW()) AS secs" & _
                            " FROM doc_edit_locks WHERE doc_id=" & SqlInt(idW) & _
                            " AND user_id <> " & SqlInt(myUid) & _
                            " AND hb_time >= DATE_SUB(NOW(), INTERVAL 90 SECOND)")
    Do While Not rsLk.EOF
        oneJson = "{""name"":""" & Server.HTMLEncode(rsLk("user_name") & "") & """,""secs"":" & CLng(rsLk("secs") & "") & "}"
        If othersJson <> "" Then othersJson = othersJson & ","
        othersJson = othersJson & oneJson
        rsLk.MoveNext
    Loop
    rsLk.Close
    Set rsLk = Nothing
End If
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
Response.Write "{""ok"":true,""others"":["
Response.Write othersJson
Response.Write "]}"
%>
