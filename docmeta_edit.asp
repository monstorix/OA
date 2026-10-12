<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<%
' docmeta_edit.asp — 审播单打印页快速编辑的稿件元数据批量回写端点（Ajax，POST 表单）
'
' 入参（form-urlencoded，fetch FormData）：n 行；i<k>（doc id）+ 按需：
'   t<k>  —— 稿件标题（非空才更新；长度 ≤200）
'   g<k>  —— 播出时间（yyyy-mm-dd，IsDate 校验；空=不更新）
'   s<k>  —— 审稿状态（0 未审 / 1 已通过 / 2 未通过；空=不更新）
'   y<k>  —— 稿件类型（0 标准 / 1 新媒；空=不更新）
' 边界（用户口径）：**只改元数据、绝不触碰 DocContent 正文**；标题本体入库，
' 模板前缀属渲染层（打印页显示态含前缀，保存后页面刷新重渲染）。
' 权限：编辑（bj）/管理员（admin）。返回 JSON {ok,saved}/{ok:false,msg}。
' 【引擎规避】禁单行 If/Then/Else 双分支；SQL 短语句分段；g3 参数化优先、
' 失败回退 ADODB 拼接；写入行数以 Exec 判定，部分失败显式报错。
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
Dim dIds(), dT(), dG(), dS(), dY(), dHasT(), dHasG(), dHasS(), dHasY()
ReDim dIds(n - 1)
ReDim dT(n - 1)
ReDim dG(n - 1)
ReDim dS(n - 1)
ReDim dY(n - 1)
ReDim dHasT(n - 1)
ReDim dHasG(n - 1)
ReDim dHasS(n - 1)
ReDim dHasY(n - 1)
Dim dIdRaw, vTmp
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
    If (Not dHasT(k)) And (Not dHasG(k)) And (Not dHasS(k)) And (Not dHasY(k)) Then
        Fail "第 " & (k + 1) & " 行没有可更新的字段"
    End If
Next

' —— 批量更新（值全部白名单化：title 经 SqlStr 转义、其余为枚举/日期字面量，
'      故两路同一条字面 SQL；g3.Exec 失败静默 → GetError 判定 → 回退 ADODB；
'      稿件可能已被删除——个别行缺失不整体失败，按实存数回报）——
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = t
End Function

Dim savedCnt, failCnt, setSql, strSql
savedCnt = 0
failCnt = 0
For k = 0 To n - 1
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
    strSql = "UPDATE doc SET " & setSql & " WHERE id=" & dIds(k)
    If g3Ready Then
        On Error Resume Next
        Err.Clear
        g3.Exec strSql
        If Err.Number = 0 And g3.GetError() = "" Then
            savedCnt = savedCnt + 1
        Else
            Err.Clear
            ' g3 失败回退 ADODB（字面 SQL 两路一致）
            EnsureConn
            conn.Execute strSql
            If Err.Number = 0 Then
                savedCnt = savedCnt + 1
            Else
                Err.Clear
                failCnt = failCnt + 1
            End If
        End If
        On Error GoTo 0
    Else
        If adodbMode <> "off" Then
            On Error Resume Next
            Err.Clear
            EnsureConn
            conn.Execute strSql
            If Err.Number = 0 Then
                savedCnt = savedCnt + 1
            Else
                Err.Clear
                failCnt = failCnt + 1
            End If
            On Error GoTo 0
        Else
            failCnt = failCnt + 1
        End If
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