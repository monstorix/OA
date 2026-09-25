<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_pick.asp — 系统稿件拣选接口（串联单编排页搜索用）
' 入参：kw —— 标题关键字（可空=取最新）；type —— 0 标准 / 1 新媒 / 空=全部
' 返回：JSON {"ok":true,"items":[{"id":N,"title":"...","rep":"...","type":N,"date":"yyyy-mm-dd"}]}
' LIKE 关键字经 RnSqlLike 转义；仅 20 条 LIMIT，轻量查询。
Response.ContentType = "application/json"
Response.Charset = "utf-8"

If Session("jb") = "" Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""登录状态已失效""}"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""无权限""}"
    Response.End
End If

Dim kw, kwT, typeF, strSql, rsL, outItems, itN, rdId, addMap, rsA
kw = Trim(Request.QueryString("kw") & "")
typeF = Trim(Request.QueryString("type") & "")
If typeF <> "0" And typeF <> "1" Then typeF = ""

' 已加入标记：rd=串联单 id 时预取本单已含稿件 id 一次（避免逐行 EXISTS），
' 供编排页把「已在单中」的稿件标记出来并禁用加入——从源头防重复
rdId = RnValLng(Request.QueryString("rd"))
Set addMap = Server.CreateObject("Scripting.Dictionary")
If rdId > 0 Then
    Set rsA = RnQ("SELECT doc_id FROM rundown_item WHERE rundown_id=" & rdId & " AND doc_id > 0")
    Do While Not rsA.EOF
        addMap(CLng(rsA("doc_id") & "")) = 1
        rsA.MoveNext
    Loop
    rsA.Close
    Set rsA = Nothing
End If

strSql = "SELECT d.id, d.DocTitle, u.username AS rname, d.type+0 AS typeNum, DATE_FORMAT(d.Docdata, '%Y-%m-%d') AS dd"
strSql = strSql & " FROM doc d LEFT JOIN oauser u ON u.id = d.Reporter WHERE 1=1"
If typeF <> "" Then
    strSql = strSql & " AND d.type=" & CLng(typeF)
End If
If kw <> "" Then
    kwT = RnSqlLike(kw)
    strSql = strSql & " AND d.DocTitle LIKE '%" & kwT & "%' ESCAPE '\\'"
End If
strSql = strSql & " ORDER BY d.id DESC LIMIT 20"

outItems = ""
itN = 0
Set rsL = RnQ(strSql)
Do While Not rsL.EOF
    If itN > 0 Then outItems = outItems & ","
    outItems = outItems & "{""id"":" & CLng(rsL("id") & "")
    outItems = outItems & ",""title"":" & RnJsonStr(rsL("DocTitle") & "")
    outItems = outItems & ",""rep"":" & RnJsonStr(rsL("rname") & "")
    outItems = outItems & ",""type"":" & CLng(rsL("typeNum") & "")
    outItems = outItems & ",""date"":" & RnJsonStr(rsL("dd") & "")
    outItems = outItems & ",""added"":" & IIf(addMap.Exists(CLng(rsL("id") & "")), "true", "false") & "}"
    itN = itN + 1
    rsL.MoveNext
Loop
rsL.Close
Set rsL = Nothing

RnRelease
Response.Write "{""ok"":true,""items"":[" & outItems & "]}"
%>
