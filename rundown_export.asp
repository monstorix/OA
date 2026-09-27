<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' rundown_export.asp — 串联单批量导出接口（供 rundown.asp 批量打包下载 fetch）
' 入参：ids —— 串联单 ID CSV（纯数字、去重、≤30）；tpl —— 可选模板覆盖
'      （0=各单按自身 tpl_id，缺失回退首个模板/内置默认）
' 返回：JSON {"ok":true,"docs":[{"id":N,"name":"日期_标题","html":"<Word兼容doc全文档>"}]}
'      html 为完整 Word 兼容文档（横向 A4 表格），ZIP 封装由前端 ziputil.js 完成。
' 【引擎规避】短语句拼接；无单行双分支 If；不读原始 DATETIME（DATE_FORMAT）。
Response.ContentType = "application/json"
Response.Charset = "utf-8"

If Session("jb") = "" Or Not RnReady() Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""登录状态已失效或数据未就绪""}"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""无权限""}"
    Response.End
End If

' —— 选单两种入口：ids（页面勾选）或 from/to/col（日期段 + 栏目，跨日输出）——
' 日期段模式服务端解析单据列表（按日期、ID 排序），上限 50 份
Dim idList, parts, j, seg, idDic, idArr, rangeMode, rfFrom, rfTo, rfCol, rfTpl
Dim rangeSql, rsL0
Set idDic = Server.CreateObject("Scripting.Dictionary")
rangeMode = False
rfFrom = Trim(Request.QueryString("from") & "")
rfTo = Trim(Request.QueryString("to") & "")
rfCol = Trim(Request.QueryString("col") & "")
If rfFrom <> "" Or rfTo <> "" Then
    rangeMode = True
    rfFrom = DateNorm(rfFrom, "date")
    rfTo = DateNorm(rfTo, "date")
    If rfFrom = "" Then rfFrom = rfTo
    If rfTo = "" Then rfTo = rfFrom
    If rfFrom = "" Then
        RnRelease
        Response.Write "{""ok"":false,""msg"":""日期段无效""}"
        Response.End
    End If
    rangeSql = "SELECT id FROM rundown WHERE rdate BETWEEN '" & RnSqlStr(rfFrom) & "' AND '" & RnSqlStr(rfTo) & "'"
    If rfCol <> "" Then
        rangeSql = rangeSql & " AND colname='" & RnSqlStr(rfCol) & "'"
    End If
    ' 模板＝多条件筛选之一（与栏目同性质）：只导出用该模板建的串联单。
    ' 过滤后每条单据的自身模板即所选模板，故渲染仍走「覆盖 tpl_id」分支，二者结果等价
    rfTpl = RnValLng(Request.QueryString("tpl"))
    If rfTpl > 0 Then
        rangeSql = rangeSql & " AND tpl_id=" & rfTpl
    End If
    rangeSql = rangeSql & " ORDER BY rdate, id LIMIT 51"
    Set rsL0 = RnQ(rangeSql)
    Do While Not rsL0.EOF
        If idDic.Count >= 51 Then Exit Do
        idDic.Add CLng(rsL0("id") & ""), True
        rsL0.MoveNext
    Loop
    rsL0.Close
    Set rsL0 = Nothing
    If idDic.Count = 0 Then
        RnRelease
        Response.Write "{""ok"":false,""msg"":""该日期段（含栏目、模板筛选）没有串联单""}"
        Response.End
    End If
    If idDic.Count > 50 Then
        RnRelease
        Response.Write "{""ok"":false,""msg"":""该日期段超过 50 份，请缩小日期范围或指定栏目""}"
        Response.End
    End If
Else
    idList = Trim(Request.QueryString("ids") & "")
    parts = Split(idList, ",")
    For j = 0 To UBound(parts)
        seg = Trim(parts(j))
        If seg <> "" And Len(seg) <= 9 Then
            If IsNumeric(seg) And InStr(seg, ".") = 0 Then
                If Not idDic.Exists(CLng(seg)) Then idDic.Add CLng(seg), True
            End If
        End If
    Next
    If idDic.Count = 0 Then
        RnRelease
        Response.Write "{""ok"":false,""msg"":""未选择串联单""}"
        Response.End
    End If
    If idDic.Count > 50 Then
        RnRelease
        Response.Write "{""ok"":false,""msg"":""一次最多导出 50 份串联单""}"
        Response.End
    End If
End If
idArr = idDic.Keys

Dim tplReq, siteName
tplReq = RnValLng(Request.QueryString("tpl"))
siteName = SiteYamlValue("site.name", "融媒体稿件系统")

' 输出格式：fmt=txt → 返回纯文本（模板「纯文本导出」令牌合成，与打印页「纯文本」同一助手）；
' 默认（或 fmt=doc）→ 返回表格 HTML（原有行为）。纯文本只有 text 字段，不返回 body/html
Dim fmtTxt
fmtTxt = False
If LCase(Trim(Request.QueryString("fmt") & "")) = "txt" Then fmtTxt = True

' 空白补记行：默认 8 行（与打印页一致），?blank=N（0~20）可覆盖
Dim blankRows, blankRaw2
blankRaw2 = Trim(Request.QueryString("blank") & "")
If blankRaw2 = "" Then
    blankRows = 8
Else
    blankRows = RnValLng(blankRaw2)
End If
If blankRows < 0 Then blankRows = 0
If blankRows > 20 Then blankRows = 20
Dim totSec, badDurCnt, durLine

Dim k, curId, rsL, rdTitle, rdDateS, rdTplId, tplArr, itCnt, strSql, rdCol, hdTitle
Dim itCols, itTitles, itReps, itDurs, itSrcs, itRems, rdItems, pi
Dim headLine, bodyHtml, bodyText, docName, firstDoc

Response.Write "{""ok"":true,""docs"":["
firstDoc = True
For k = 0 To UBound(idArr)
    curId = CLng(idArr(k))
    Set rsL = RnQ("SELECT title, tpl_id, colname, DATE_FORMAT(rdate, '%Y-%m-%d') AS rdateS FROM rundown WHERE id=" & curId)
    If Not rsL.EOF Then
        rdTitle = rsL("title") & ""
        rdTplId = RnValLng(rsL("tpl_id"))
        rdCol = rsL("colname") & ""
        rdDateS = rsL("rdateS") & ""
        rsL.Close
        Set rsL = Nothing
        ' 模板解析：覆盖 → 单据 tpl_id → 首个模板 → 内置默认
        If tplReq > 0 Then rdTplId = tplReq
        tplArr = RnTplById(rdTplId)
        If Not IsArray(tplArr) Then
            Set rsL = RnQ("SELECT id FROM rundown_tpl ORDER BY id LIMIT 1")
            If Not rsL.EOF Then
                tplArr = RnTplById(CLng(rsL("id") & ""))
            End If
            rsL.Close
            Set rsL = Nothing
        End If
        If Not IsArray(tplArr) Then
            tplArr = Array(0, "默认模板", 0, "seq,colname,title,reporter,duration,source,remark", "{sitename} 播出串联单", "制作,审核", "", 0, 0, "", "{type}{col}", 0, "", "")
        End If
        ' 条目装载
        itCnt = 0
        ReDim itCols(199)
        ReDim itTitles(199)
        ReDim itReps(199)
        ReDim itDurs(199)
        ReDim itSrcs(199)
        ReDim itRems(199)
        ReDim rdItems(199)
        strSql = "SELECT colname, title, reporter, duration, source, remark FROM rundown_item WHERE rundown_id=" & curId
        strSql = strSql & " ORDER BY sortno, id"
        Set rsL = RnQ(strSql)
        Do While Not rsL.EOF
            If itCnt > 199 Then Exit Do
            itCols(itCnt) = rsL("colname") & ""
            ' 整单栏目继承：条目留空时回填本单栏目
            If itCols(itCnt) = "" Then itCols(itCnt) = rdCol
            itTitles(itCnt) = rsL("title") & ""
            itReps(itCnt) = rsL("reporter") & ""
            itDurs(itCnt) = rsL("duration") & ""
            itSrcs(itCnt) = rsL("source") & ""
            itRems(itCnt) = rsL("remark") & ""
            rdItems(itCnt) = Array(0, itCnt + 1, 1, 0, itCols(itCnt), itTitles(itCnt), itReps(itCnt), itDurs(itCnt), itSrcs(itCnt), itRems(itCnt))
            itCnt = itCnt + 1
            rsL.MoveNext
        Loop
        rsL.Close
        Set rsL = Nothing
        ' 【表头前缀开关】模板 headprefix=1 时表头 {title} 取【整单栏目】+本单标题
        ' （串联单为整单，无平台/类型，仅 {col} 有值）；默认 0 仍为原单标题
        hdTitle = rdTitle
        If UBound(tplArr) >= 11 Then
            If tplArr(11) = 1 Then hdTitle = RnPrefixByPat(tplArr(10), "", "", rdCol) & rdTitle
        End If
        headLine = RnHeadText(tplArr(4), siteName, rdDateS, hdTitle)
        ' 总时长（分/秒口径）+ 不可识别计数提示；**仅当模板启用了 duration 列才输出**
        durLine = ""
        If RnColOn(tplArr, "duration") Then
            totSec = RnDurSum(rdItems, itCnt, badDurCnt)
            durLine = "　总时长：" & RnDurHuman(totSec)
            If badDurCnt > 0 Then
                durLine = durLine & "（另有 " & badDurCnt & " 条时长待核）"
            End If
        End If
        bodyHtml = "<h1 class=""rd-head"">" & RnHTM(headLine) & "</h1>"
        bodyHtml = bodyHtml & "<p class=""rd-subline"">播出日期：" & RnHTM(rdDateS) & durLine & "</p>"
        bodyHtml = bodyHtml & RnRenderTable(tplArr, rdDateS, rdTitle, rdItems, itCnt, blankRows)
        docName = rdDateS & "_" & rdTitle
        ' 纯文本（fmt=txt）：与打印页「纯文本」按钮同一助手，保证两边口径一致
        bodyText = ""
        If fmtTxt Then
            bodyText = RnTextExport(tplArr, siteName, rdDateS, rdTitle, rdCol, rdItems, itCnt)
        End If
        If Not firstDoc Then Response.Write ","
        Response.Write "{""id"":" & curId & ",""name"":" & RnJsonStr(docName)
        Response.Write ",""paper"":" & RnValLng(tplArr(8))
        If fmtTxt Then
            Response.Write ",""text"":" & RnJsonStr(bodyText) & "}"
        Else
            ' body 供前端「合并为单文件」拼接（分页）；html 为整份 Word 文档（逐个下载用）
            Response.Write ",""body"":" & RnJsonStr(bodyHtml)
            Response.Write ",""html"":" & RnJsonStr(RnWordDocHtml(headLine, bodyHtml, tplArr(8))) & "}"
        End If
        firstDoc = False
    Else
        rsL.Close
        Set rsL = Nothing
    End If
Next
Response.Write "]}"

RnRelease
%>
