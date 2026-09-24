<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docexport.asp — 稿件批量下载内容接口（act=list，供 gjgl 批量下载模式 fetch 调用）
'
' 入参：ids —— 记录号 CSV（仅接受 1-9 位纯数字，去重，单次 ≤ 50 个）
' 返回：JSON {"ok":true,"docs":[{"id":N,"title":"...","html":"..."},...]}
'       html 为 doc.DocContent 原文（编辑器保存的 HTML，含旧稿遗留样式块）；
'       ZIP 封装与 Word 兼容文档外壳由前端 batchdl.js 完成，服务端零二进制处理。
' 权限：登录用户；记者（jz）仅能取回「主记者=本人 或 绑定表在册」的稿件
'      （与 DocEdit 读端同口径）；编辑/管理员不限。
'
' 【引擎规避 2.3.22】全文不使用单行 If/Then/Else 双分支（块栈损坏编译缺陷）；
' SQL 一律短语句分段拼接（长 & _ 链折叠缺陷）；不读任何 DATETIME 列
' （免非 UTC 时区下 ADODB 变体日期 +8h 偏移问题）。
' LONGTEXT 按主键逐条单独取（避免长字段与短列混查的 ODBC 游标问题，
' 与 DocEdit 元数据/正文分查同口径）。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
' 【防缓存强制化】GET 接口禁缓存（详见 keepalive.asp 头注）：本接口返回鉴权后
' 稿件正文，被中间层/浏览器缓存既有陈旧正文风险也有越权缓存风险，必须 no-store
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

' 【G3DB 迁移】正文读取走 Q()：G3DB 优先（g3conn.asp），失败经 EnsureConn
' 现场建连后回退 ADODB——SQL 文本两路完全一致
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then
        EnsureConn
        Set r = conn.Execute(sql)
    End If
    Set Q = r
End Function

Dim role, okSession
role = Session("jb") & ""
okSession = True
' 【CONN_MODE Stage A】lazy：connReady 在 EnsureConn 前不可判定，鉴权只看会话；
' 库不可达时由下方 Q 回退路径的 EnsureConn 现场暴露
If role = "" Then okSession = False
If Not okSession Then
    CloseConn
    Response.Write "{""ok"":false,""msg"":""登录状态已失效，请重新登录""}"
    Response.End
End If

' —— ID 清单解析：CSV → 去重数字集合（Dictionary 保序），纯数字扫描不用
' IsNumeric（规避 1e3 / &HFF / 1,234 等歧义），超 9 位拒绝（溢出防护）——
Dim idList, parts, j, seg, idDic, idArr, strSql
Set idDic = Server.CreateObject("Scripting.Dictionary")
idList = Trim(Request.QueryString("ids") & "")
parts = Split(idList, ",")
For j = 0 To UBound(parts)
    seg = Trim(parts(j))
    If seg <> "" And Len(seg) <= 9 Then
        If PureDigits(seg) Then
            If Not idDic.Exists(CLng(seg)) Then idDic.Add CLng(seg), True
        End If
    End If
Next
If idDic.Count = 0 Then
    CloseConn
    Set conn = Nothing
    Response.Write "{""ok"":false,""msg"":""未指定要下载的记录号""}"
    Response.End
End If
If idDic.Count > 50 Then
    CloseConn
    Set conn = Nothing
    Response.Write "{""ok"":false,""msg"":""一次最多下载 50 篇稿件，请缩小选择范围""}"
    Response.End
End If
idArr = idDic.Keys

' —— 角色范围：记者仅本人主记或绑定在册的稿件（ScoreReady 为 False 时
' 绑定表不存在，退化为仅主记者口径，绝不越权放行）——
Dim scopeSql, uid
scopeSql = ""
If role = "jz" Then
    uid = Session("user_id") & ""
    If Not IsNumeric(uid) Then uid = "0"
    scopeSql = " AND (d.Reporter=" & CLng(uid)
    If ScoreReady() Then
        scopeSql = scopeSql & " OR EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=" & CLng(uid) & ")"
    End If
    scopeSql = scopeSql & ")"
End If

' —— 逐条按主键取正文并流式输出 JSON（Response.Write 直写，不攒大字符串）——
Dim k, curId, rsD, docTitleV, docHtmlV, firstDoc, foundCnt
firstDoc = True
foundCnt = 0
Response.Write "{""ok"":true,""docs"":["
For k = 0 To UBound(idArr)
    curId = CLng(idArr(k))
    strSql = "SELECT DocTitle, DocContent FROM doc d WHERE d.id=" & curId
    strSql = strSql & scopeSql
    Set rsD = Q(strSql)
    EnsureConn
rsD.Open strSql, conn, 1, 1
    If Not rsD.EOF Then
        docTitleV = rsD("DocTitle") & ""
        docHtmlV = rsD("DocContent") & ""
        rsD.Close
        Set rsD = Nothing
        foundCnt = foundCnt + 1
        If Not firstDoc Then Response.Write ","
        Response.Write "{""id"":" & curId & ",""title"":" & JsonStr(docTitleV) & ",""html"":" & JsonStr(docHtmlV) & "}"
        firstDoc = False
    Else
        rsD.Close
        Set rsD = Nothing
    End If
Next
Response.Write "]"
Response.Write ",""found"":" & foundCnt & "}"

CloseConn
Set conn = Nothing

' —— 纯数字扫描（跨平台约束：不用 RegExp 对象）——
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

' —— JSON 字符串序列化：反斜杠最先加倍，控制字符转 \u00XX（其余罕见控制符
' 会使 JSON.parse 失败，故全量清洗），引号/回车/换行/制表随后转义——
Function JsonStr(ByVal s)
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
    JsonStr = """" & t & """"
End Function
%>
