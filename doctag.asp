<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' doctag.asp — 列表页（稿件库/搜索）批量挂接标签接口，供 js/batchdl.js fetch 调用
'
' 入参：ids —— 记录号 CSV（仅接受 1-9 位纯数字，去重，单次 ≤ 50，与批量下载同口径）
'       tag —— 目标标签 id（tags.id）
' 语义（与标签三分类一致）：
'       kind=2 类型标签 → 一稿一个：先清该稿已有类型标签关联，再挂新的；
'       kind=3 专栏标签 → 可多个：仅补挂未挂接的稿件（重复执行幂等）；
'       kind=1 平台标签 → 拒绝（平台归属由 doc.type 决定，不落 doc_tags）
'       绑定表主键为 (doc_id, tags_id)，两条写语句均以 NOT IN / 先清后挂保证幂等，
'       g3 判定失败回退 ADODB 重试时不会产生重复行。
' 权限：编辑(bj)/管理员(admin)——与标签管理页同口径；记者调用返回 JSON 错误
' 返回：{"ok":true,"kind":2,"tag":"时政","added":3,"cleared":2,"msg":"..."}
'       失败：{"ok":false,"msg":"..."}
'
' 【引擎规避 2.3.22】全文不使用单行 If/Then/Else 双分支（块栈损坏编译缺陷）；
' SQL 短语句分段拼接；不读任何 DATETIME 列（免非 UTC 时区变体日期偏移）。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
' 本接口按会话鉴权并写入数据，禁中间层/浏览器缓存（同 docexport.asp）
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

' —— 只读查询：G3DB 优先（g3conn.asp），失败经 EnsureConn 现场建连后回退 ADODB ——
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

' —— 写入：复用 docplain.asp 的 W()（g3.Exec 优先 / ADODB 回退双路下发，幂等语句专用），
' 本页不再定义同名过程；成败由执行前后 COUNT 差自校验（见下）——
' 切勿在本页定义名为 W 的过程：与 docplain 的 Sub W 重名（引擎行为不可依赖）

' —— 纯数字扫描（跨平台约束：不用 RegExp 对象；兼作溢出防护）——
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

' —— 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
' （与 gjgl/search/tags 各页同名函数同口径；本页独立，模板成本低于跨页 include）——
Function TagColor(ByVal c)
    Dim t, j, ch, ok
    t = Trim(c & "")
    If t = "" Then
        TagColor = "#E5ECF9"
        Exit Function
    End If
    ok = True
    For j = 1 To Len(t)
        ch = Mid(t, j, 1)
        If InStr("#0123456789abcdefABCDEF", ch) = 0 Then
            ok = False
            Exit For
        End If
    Next
    If ok And Len(t) <= 7 Then
        TagColor = t
    Else
        TagColor = "#E5ECF9"
    End If
End Function

' —— JSON 字符串序列化（反斜杠最先加倍，控制字符全量转 \u00XX，与 docexport 同款）——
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

' —— 统一错误出口：关连接 → 输出 JSON → 结束响应 ——
Sub Fail(ByVal m)
    CloseConn
    Set conn = Nothing
    Response.Write "{""ok"":false,""msg"":" & JsonStr(m) & "}"
    Response.End
End Sub

' —— 鉴权：仅编辑/管理员（标签管理页同口径）——
Dim role
role = Session("jb") & ""
If role <> "bj" And role <> "admin" Then
    Fail "只有编辑或管理员可以批量挂接标签"
End If

' —— 目标标签校验：存在性 + 分类（kind 列未就绪时全部按专栏处理）——
Dim tagId, tagIdS, tagName, tagKind, tagColorV, rsT, kN
tagIdS = Trim(Request.QueryString("tag") & "")
tagId = 0
If tagIdS <> "" And Len(tagIdS) <= 9 Then
    If PureDigits(tagIdS) Then tagId = CLng(tagIdS)
End If
If tagId = 0 Then
    Fail "未指定要挂接的标签"
End If
tagName = ""
tagKind = 0
' 变量名勿用 tagColor：与下方 TagColor() 函数同名会互相遮蔽（实测取值为空）
tagColorV = "#E5ECF9"
Set rsT = Nothing
If TagKindReady() Then
    Set rsT = Q("SELECT name, color, kind+0 AS kN FROM tags WHERE id=" & tagId)
Else
    Set rsT = Q("SELECT name, color, 3 AS kN FROM tags WHERE id=" & tagId)
End If
If Not IsEmpty(rsT) Then
    If Not rsT.EOF Then
        tagName = rsT("name") & ""
        tagColorV = TagColor(rsT("color") & "")
        kN = rsT("kN") & ""
        If IsNumeric(kN) Then tagKind = CLng(kN)
    End If
    rsT.Close
    Set rsT = Nothing
End If
If tagName = "" Then
    Fail "标签不存在或已被删除，请刷新页面后重试"
End If
If tagKind = 1 Then
    Fail "平台标签（标准/新媒）由稿件类型决定，不能手动挂接"
End If
' 其余值（含 0/NULL 等非法分类）一律按专栏处理，与标签管理页降级口径一致
If tagKind <> 2 Then tagKind = 3

' —— ID 清单解析：CSV → 去重数字集合（Dictionary 保序），与 docexport 同口径 ——
Dim parts, j, seg
Dim idDic, idArr, idCsv
Set idDic = Server.CreateObject("Scripting.Dictionary")
parts = Split(Trim(Request.QueryString("ids") & ""), ",")
For j = 0 To UBound(parts)
    seg = Trim(parts(j))
    If seg <> "" And Len(seg) <= 9 Then
        If PureDigits(seg) Then
            If Not idDic.Exists(CLng(seg)) Then idDic.Add CLng(seg), True
        End If
    End If
Next
If idDic.Count = 0 Then
    Fail "未指定要处理的记录号"
End If
If idDic.Count > 50 Then
    Fail "一次最多处理 50 篇稿件，请缩小选择范围"
End If
idArr = idDic.Keys
idCsv = ""
For j = 0 To UBound(idArr)
    If idCsv <> "" Then idCsv = idCsv & ","
    idCsv = idCsv & CLng(idArr(j))
Next

' —— 有效稿件数（记录号可能已删除或被越权转来；此处仅计数，随后各语句只作用于存在的行）——
Dim docsCnt, rsC
Set rsC = Q("SELECT COUNT(*) AS cnt FROM doc WHERE id IN (" & idCsv & ")")
docsCnt = 0
If Not IsEmpty(rsC) Then
    If Not rsC.EOF Then docsCnt = CLng("0" & (rsC("cnt") & ""))
    rsC.Close
    Set rsC = Nothing
End If
If docsCnt = 0 Then
    Fail "所选记录号对应的稿件都不存在（可能已被删除），请刷新页面后重试"
End If

' —— 执行：类型标签先清后挂；专栏标签仅补挂未挂接行 ——
Dim clearedCnt, beforeCnt, afterCnt, addedCnt, strSql
clearedCnt = 0
beforeCnt = 0
afterCnt = 0
addedCnt = 0

If tagKind = 2 Then
    Set rsC = Q("SELECT COUNT(*) AS cnt FROM doc_tags dt" & _
                " INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2" & _
                " WHERE dt.doc_id IN (" & idCsv & ")")
    If Not IsEmpty(rsC) Then
        If Not rsC.EOF Then clearedCnt = CLng("0" & (rsC("cnt") & ""))
        rsC.Close
        Set rsC = Nothing
    End If
    strSql = "DELETE dt FROM doc_tags dt"
    strSql = strSql & " INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2"
    strSql = strSql & " WHERE dt.doc_id IN (" & idCsv & ")"
    W strSql
End If

Set rsC = Q("SELECT COUNT(*) AS cnt FROM doc_tags WHERE tags_id=" & tagId & " AND doc_id IN (" & idCsv & ")")
If Not IsEmpty(rsC) Then
    If Not rsC.EOF Then beforeCnt = CLng("0" & (rsC("cnt") & ""))
    rsC.Close
    Set rsC = Nothing
End If

strSql = "INSERT INTO doc_tags (doc_id, tags_id)"
strSql = strSql & " SELECT d.id, " & tagId & " FROM doc d"
strSql = strSql & " WHERE d.id IN (" & idCsv & ")"
strSql = strSql & " AND d.id NOT IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & tagId & ")"
W strSql

Set rsC = Q("SELECT COUNT(*) AS cnt FROM doc_tags WHERE tags_id=" & tagId & " AND doc_id IN (" & idCsv & ")")
If Not IsEmpty(rsC) Then
    If Not rsC.EOF Then afterCnt = CLng("0" & (rsC("cnt") & ""))
    rsC.Close
    Set rsC = Nothing
End If
addedCnt = afterCnt - beforeCnt
If addedCnt < 0 Then addedCnt = 0

' 成败自校验：INSERT...SELECT 的预期新增数 = 有效稿件数 − 执行前已挂数
' （g3.Exec 失败静默，写后 COUNT 差是唯一可靠判据；不足即报错，避免「假成功」）
If addedCnt <> docsCnt - beforeCnt Then
    Fail "标签挂接未完全成功（应处理 " & docsCnt & " 篇、实际新增 " & addedCnt & " 条），请刷新页面重试"
End If

' —— 回执文案 + 徽章 HTML（与列表页渲染同款：统一规范 tag + has-icon + tag-badge，
' 种类只靠分类图标区分——类型 tag / 专栏 hash；前端据此在当前页选中行即时补挂）——
Dim okMsg, badgeHtml
If tagKind = 2 Then
    okMsg = "已将 " & addedCnt & " 篇稿件设为类型标签「" & tagName & "」"
    If clearedCnt > 0 Then
        okMsg = okMsg & "（替换掉原有类型标签关联 " & clearedCnt & " 条）"
    End If
    badgeHtml = "<span class=""tag has-icon tag-badge tag-type"" style=""background:" & tagColorV & """ title=""类型标签""><i data-lucide=""tag""></i>" & Server.HTMLEncode(tagName) & "</span> "
Else
    okMsg = "已为 " & addedCnt & " 篇稿件挂接专栏标签「" & tagName & "」"
    If beforeCnt > 0 Then
        okMsg = okMsg & "，" & beforeCnt & " 篇此前已挂接（未重复处理）"
    End If
    badgeHtml = "<span class=""tag has-icon tag-badge tag-col"" style=""background:" & tagColorV & """ title=""专栏标签""><i data-lucide=""hash""></i>" & Server.HTMLEncode(tagName) & "</span> "
End If
If addedCnt = 0 And tagKind = 3 Then
    okMsg = "所选 " & docsCnt & " 篇稿件均已挂接专栏标签「" & tagName & "」，无需重复处理"
End If

CloseConn
Set conn = Nothing
Response.Write "{""ok"":true,""kind"":" & tagKind & ",""tag"":" & JsonStr(tagName)
Response.Write ",""added"":" & addedCnt & ",""cleared"":" & clearedCnt
Response.Write ",""badge"":" & JsonStr(badgeHtml)
Response.Write ",""msg"":" & JsonStr(okMsg) & "}"
%>