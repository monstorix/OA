<% @language="vbscript" %>
<!--#include file="./config.asp"-->
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="platcfg.asp"-->
<!--#include file="docplain.asp"-->
<%
' 稿件搜索页
' 说明：原页面依赖 SelectDate.asp 的 IE 日历控件，现改用 HTML5 原生 <input type="date">；
' 原通过 session("Sql") 传递整条 SQL 翻页，现仅保存 WHERE 条件，配合 MySQL LIMIT 分页
' 内容检索：正文（DocContent）已迁移为 HTML 长文本。关键字默认对标题与正文
' 同时模糊命中，高级筛选中的「关键字范围」可限定为仅标题 / 仅正文 / 全部；
' 采用双侧空白不敏感匹配——标题/正文与关键字均剔除全部空白后比对，
' 空格数量/全半角/被内联标签切断的差异全部免疫。标题匹配用 doc.DocTitlePlain、
' 正文匹配用 doc.DocPlain 生成列（均 STORED，写入时数据库自动重建），
' 查询侧免逐行正则。范围含标题时标题命中的稿件排序优先于仅正文命中；
' 排序条件随 WHERE 一并存入 Session，保证翻页时结果顺序一致
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim strSql, rs, rsCount, iLoop
Dim iPageNum, iRowsPerPage, totalRecords, totalPages, strWhere, strOrder
Dim kw, kwLike, kwScope, jzmc, gjdata, docdata, docdataks, docdatajs, tagid
Dim rowId, docTitle, docSubmit, docPlay, docReporter
Dim docTags, rsT, docType
Dim hasAdvanced, optSel
Dim ownUidS, ownExpr, isOwn
Dim extraMap, extraCnt, tagMap, curHtml, pageIds, firstId, curId
Dim rowMap, rowOrder, rid, rowArr, ownFlagV

' 转义单引号，防止用户输入破坏 SQL 结构（MySQL/SQLite 通用写法）
Function SqlStr(s)
    SqlStr = Replace(Trim(s & ""), "'", "''")
End Function

' LIKE 通配符转义（\ % _ 前加 \，默认转义符即 \；与 tags.asp 一致）
Function SqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    SqlLike = t
End Function

' 关键字空白剥离：剔除全部空白（含全角空格 U+3000）。
' 旧稿文本中的空格经 Word/HTML 转换后被 <span> 切断、数量不定，
' 双侧（关键字与文本）统一剔除空白后比对，空格数量/类型差异全部免疫。
' 【09-24 约束解除】VBScript.RegExp 为引擎原生（Go RE2），字符类
' [\t\n\v\f\r \x{3000}]+ 全局替换与原纯字符遍历等价（探针实测 7 种空白）；
' 仅用于关键字/标题等短串，与 SQL 侧 DocPlain 的剥离口径一致
Function StripSpace(ByVal s)
    Dim re
    Set re = Server.CreateObject("VBScript.RegExp")
    re.Pattern = "[\t\n\v\f\r \x{3000}]+"
    re.Global = True
    StripSpace = re.Replace(s & "", "")
    Set re = Nothing
End Function

' SQL 侧文本规范化表达式（与 StripSpace 口径一致）：
' 正文直接使用 DocPlain 生成列、标题使用 DocTitlePlain 生成列（均 STORED，
' 由 docplain.asp 自适应层检测补建；写入时数据库自动重建）——WHERE 过滤与
' 「标题命中优先」排序每行都要求值标题表达式，生成列免逐行正则，实测较查询时
' 计算大幅提速
' （生成列表达式需 MariaDB 10.0.5+/MySQL 8.0+，本库 MariaDB 12.3 已验证）
Function TitlePlainExpr()
    TitlePlainExpr = TitlePlainExprOf()
End Function

' 正文匹配表达式：经 docplain.asp 自适应——有 DocPlain 生成列用列名（快），
' 手动换库等场景缺列时自动补列，补列失败回退运行时正则（慢但正确）
Function ContentPlainExpr()
    ContentPlainExpr = ContentPlainExprOf()
End Function

' 截断文本并做 HTML 转义
Function CutText(s, n)
    s = CStr(s & "")
    If Len(s) > n Then
        CutText = Server.HTMLEncode(Left(s, n)) & "..."
    Else
        CutText = Server.HTMLEncode(s)
    End If
End Function

' 播出时间显示格式化：该列统一为 datetime 存储，历史数据时间部分恒为 0 点，
' 显示时剥离 0 点时间只留日期（yyyy-mm-dd，零填充）；非 0 点时间原样返回（防御性）
' （与 gjgl.asp 同名函数保持一致）
Function FormatPlayDate(ByVal s)
    Dim dt
    s = Trim(s & "")
    If Not IsDate(s) Then
        FormatPlayDate = s
        Exit Function
    End If
    dt = CDate(s)
    If Hour(dt) = 0 And Minute(dt) = 0 And Second(dt) = 0 Then
        FormatPlayDate = Year(dt) & "-" & Right("0" & Month(dt), 2) & "-" & Right("0" & Day(dt), 2)
    Else
        FormatPlayDate = s
    End If
End Function

' 样式色值白名单化：仅允许 #0-9A-F，长度 ≤7，否则回退默认色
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

If IsNumeric(Request.QueryString("iPageNum")) Then
    iPageNum = CLng(Request.QueryString("iPageNum"))
Else
    iPageNum = 1
End If
If iPageNum < 1 Then iPageNum = 1

iRowsPerPage = 20

' 构建查询条件：
'   表单提交（ssxs=shi 且非翻页回传）→ 依据表单值生成条件；表单值逐键存入
'   Session("SearchKw") 等纯字符串键，供翻页后表单回显——不用 Dictionary 对象
'   （会话序列化对对象类型不可靠，曾致翻页后搜索框回显偶发丢失）
'   翻页回传（sffy=shi）→ 复用 Session 中的条件、排序与回显键
'   直接访问 → 空条件（WHERE 1=2，沿用"未搜索不显示结果"）并清空回显键
If Request("ssxs") = "shi" And Request("sffy") <> "shi" Then
    Session("SearchKw")        = Trim(Request.Form("keyword") & "")
    Session("SearchJzmc")      = Trim(Request.Form("jzmc") & "")
    Session("SearchDocType")   = Trim(Request.Form("docType") & "")
    Session("SearchTagid")     = Trim(Request.Form("tagid") & "")
    Session("SearchGjdata")    = Trim(Request.Form("gjdata") & "")
    Session("SearchDocdata")   = Trim(Request.Form("docdata") & "")
    Session("SearchDocdataks") = Trim(Request.Form("docdataks") & "")
    Session("SearchDocdatajs") = Trim(Request.Form("docdatajs") & "")
    Session("SearchScope")     = Trim(Request.Form("scope") & "")

    strWhere = " WHERE 1=1"
    kw = Trim(Session("SearchKw") & "")
    kwLike = SqlLike(StripSpace(kw))
    ' 关键字范围：title=仅标题 content=仅正文 其余（含空）=标题与正文都筛；
    ' 白名单外的值一律归位为「全部」
    kwScope = Session("SearchScope") & ""
    If kwScope <> "title" And kwScope <> "content" Then kwScope = ""
    ' 主搜索：按「关键字范围」命中。双侧空白不敏感（关键字与文本均剔除
    ' 全部空白后比对，正文剥离 HTML 标签）——空格数量、全/半角、被内联标签
    ' 切断的差异全部免疫；纯空白关键字视为未输入
    If kwLike <> "" Then
        If kwScope = "title" Then
            strWhere = strWhere & " AND " & TitlePlainExpr() & " LIKE '%" & kwLike & "%'"
        ElseIf kwScope = "content" Then
            strWhere = strWhere & " AND " & ContentPlainExpr() & " LIKE '%" & kwLike & "%'"
        Else
            strWhere = strWhere & " AND (" & TitlePlainExpr() & " LIKE '%" & kwLike & "%' OR " & ContentPlainExpr() & " LIKE '%" & kwLike & "%')"
        End If
    End If
    jzmc = SqlStr(Session("SearchJzmc") & "")
    If jzmc <> "" Then strWhere = strWhere & " AND Reporter IN (SELECT id FROM oauser WHERE username='" & jzmc & "')"
    ' 标签筛选：选中的标签须挂在该稿件上（doc_tags 关联子查询；
    ' doc_tags 无 id 列，外层 id 无歧义）
    tagid = Session("SearchTagid") & ""
    If tagid <> "" And IsNumeric(tagid) Then strWhere = strWhere & " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & CLng(tagid) & ")"
    ' 稿件类型筛选：0=标准稿件 1=新媒
    tagid = Session("SearchDocType") & ""
    If tagid = "0" Or tagid = "1" Then strWhere = strWhere & " AND d.type=" & tagid
    gjdata = SqlStr(Session("SearchGjdata") & "")
    If gjdata <> "" Then strWhere = strWhere & " AND gjdata='" & gjdata & "'"
    docdata = SqlStr(Session("SearchDocdata") & "")
    If docdata <> "" Then strWhere = strWhere & " AND Docdata LIKE '%" & docdata & "%'"
    docdataks = SqlStr(Session("SearchDocdataks") & "")
    docdatajs = SqlStr(Session("SearchDocdatajs") & "")
    If docdataks <> "" And docdatajs <> "" Then
        ' 提交时间为 datetime（保存时写入含时刻的 Now()）：结束边界用「次日零点
        ' 前开区间」而非 <= 当日零点，否则截止日当天提交的稿件会被整批漏掉
        strWhere = strWhere & " AND Docdata >= '" & docdataks & " 00:00:00'"
        strWhere = strWhere & " AND Docdata < DATE_ADD('" & docdatajs & "', INTERVAL 1 DAY)"
    End If
    ' 排序：范围含标题（全部）时标题命中的稿件优先于仅正文命中（判定口径与
    ' WHERE 一致）；仅标题时命中行全是标题命中、仅正文时全是正文命中，
    ' 两种情况优先级排序无意义，直接按 id 倒序。排序随条件一并保存，
    ' 翻页复用保证顺序一致
    strOrder = " ORDER BY d.id DESC"
    If kwLike <> "" And kwScope = "" Then
        strOrder = " ORDER BY (" & TitlePlainExpr() & " LIKE '%" & kwLike & "%') DESC"
        strOrder = strOrder & ", d.id DESC"
    End If
    Session("SearchWhere") = strWhere
    Session("SearchOrder") = strOrder
ElseIf Request("sffy") = "shi" Then
    ' 翻页回传：条件与排序复用 Session；回显键原样生效
    strWhere = Session("SearchWhere") & ""
    strOrder = Session("SearchOrder") & ""
    If strOrder = "" Then strOrder = " ORDER BY d.id DESC"
Else
    Session("SearchKw") = ""
    Session("SearchJzmc") = ""
    Session("SearchDocType") = ""
    Session("SearchTagid") = ""
    Session("SearchGjdata") = ""
    Session("SearchDocdata") = ""
    Session("SearchDocdataks") = ""
    Session("SearchDocdatajs") = ""
    Session("SearchScope") = ""
    strWhere = " WHERE 1=2"
    strOrder = " ORDER BY d.id DESC"
    Session("SearchWhere") = strWhere
    Session("SearchOrder") = strOrder
End If

' 翻页回传时 Session 过期会使 strWhere 落空（无 WHERE 全表泄漏），安全兜底为无结果
If Trim(strWhere) = "" Then strWhere = " WHERE 1=2"

' 记者可见范围（全站检索）：所有人都能索引全站稿件；记者对非本人稿件
' （非主记者且绑定表无记录）仅可预览内容——ownFlag 逐行标记归属，决定
' 操作列是「编辑」还是「预览」；编辑/管理员维持全权，无需标记
ownExpr = ""
If Session("jb") = "jz" Then
    ownUidS = Session("user_id") & ""
    If Not IsNumeric(ownUidS) Then ownUidS = "0"
    If ScoreReady() Then
        ownExpr = " OR EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id=" & CLng(ownUidS) & ")"
    End If
End If

' 高级筛选激活标记：任一高级条件非空时，筛选区自动展开并回显
hasAdvanced = False
If (Session("SearchJzmc") & "") <> "" Or (Session("SearchDocType") & "") <> "" Or (Session("SearchTagid") & "") <> "" _
    Or (Session("SearchGjdata") & "") <> "" Or (Session("SearchDocdata") & "") <> "" _
    Or (Session("SearchDocdataks") & "") <> "" Or (Session("SearchDocdatajs") & "") <> "" _
    Or (Session("SearchScope") & "") <> "" Then
    hasAdvanced = True
End If

' MySQL 原生分页：COUNT(*) 取总数，LIMIT 偏移,行数 定位当前页。
' 主表别名 d 与列表查询一致——strWhere 中的 d.id（标签筛选）在此才能正确解析
' （doc 与 oauser JOIN 后均有 id 列，不加别名会报 Column 'id' is ambiguous）
strSql = "SELECT COUNT(*) AS cnt FROM doc d" & strWhere
' 【CONN_MODE Stage B2】漏迁补课：次级读取双路化
Set rsCount = Nothing
If g3Ready Then Set rsCount = g3.Query(strSql)
If Not g3Ready Or IsEmpty(rsCount) Then Set rsCount = conn.Execute(strSql)
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + iRowsPerPage - 1) \ iRowsPerPage
If totalPages < 1 Then totalPages = 1
If iPageNum > totalPages Then iPageNum = totalPages

' LEFT JOIN oauser 将记者ID解析为用户名（reporterName），供列表显示；
' 记者会话追加 ownFlag 归属标记（主记者或绑定表在列 → 可编辑，否则仅预览），
' EXISTS 走 doc_reporters 主键，逐行开销可忽略。
' 列表只取展示所需列、不再 SELECT d.*——DocContent/DocPlain 均为长文本，
' d.* 会把每行的正文双份整段传回 ASP，一页 20 行白白拖慢查询与渲染；
' 编辑/预览均按 id 另页取数，列表侧无需正文。
' status+0 / type+0 显式转整数返回：驱动可能把原始列按布尔/位类型映射
' 【时区适配】DATETIME 列 DATE_FORMAT 字符串化（原理同 gjgl.asp——引擎非 UTC
' 时区下 ADODB 读 DATETIME 会按 UTC 解释转本地 +8h；字符串直达零偏移）
strSql = "SELECT d.id, d.DocTitle, DATE_FORMAT(d.Docdata, '%Y-%m-%d %H:%i:%s') AS Docdata, DATE_FORMAT(d.gjdata, '%Y-%m-%d %H:%i:%s') AS gjdata, d.Reporter, d.type+0 AS typeNum"
strSql = strSql & ", u.username AS reporterName"
If ownExpr <> "" Then strSql = strSql & ", (d.Reporter = " & CLng(ownUidS) & ownExpr & ") AS ownFlag"
strSql = strSql & " FROM doc d LEFT JOIN oauser u ON d.Reporter = u.id" & strWhere
strSql = strSql & strOrder & " LIMIT " & ((iPageNum - 1) * iRowsPerPage) & ", " & iRowsPerPage
' 【G3DB 迁移】列表查询走 G3DB（g3conn.asp），不可用/失败回退 ADODB 旧路径。
' G3DB 结果集 forward-only、MoveFirst 为静默无操作（2026-09-24 探针实证）——
' 两路统一废除「收集 pageIds 后 MoveFirst 回扫」：首遍即把行字段收进 rowMap
' （doc_id → 字段数组，含记者端归属判定所需 Reporter/ownFlag），pageIds 保持
' 插入顺序，渲染按序回放，两条路径的收集与渲染代码完全一致
If g3Ready Then
    Set rs = g3.Query(strSql)
Else
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If
If IsEmpty(rs) Then
    Set rs = Server.CreateObject("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If

' 当页数据一次性预取（消除逐行 N+1 查询，与 gjgl.asp 同款）：先收集当页 doc_id
' （自增主键，无注入面）。标签一条 IN 查询取回，聚合为 doc_id → 已转义徽章 HTML；
' 合作记者（绑定表中除主记者外）同样一条 IN 查询聚合为名单/人数——原实现每行
' 发一次标签查询，一页 20 行即 20 次数据库往返。绑定表缺失（ScoreReady 为 False）
' 或空结果集时跳过合作记者——记者列退化为仅主记者
Set rowMap = Server.CreateObject("Scripting.Dictionary")
rowOrder = Array()
Set tagMap = Server.CreateObject("Scripting.Dictionary")
Set extraMap = Server.CreateObject("Scripting.Dictionary")
Set extraCnt = Server.CreateObject("Scripting.Dictionary")
If Not rs.EOF Then
    pageIds = ""
    firstId = True
    Do While Not rs.EOF
        If Not firstId Then pageIds = pageIds & ","
        pageIds = pageIds & CLng(rs("id"))
        firstId = False
        ownFlagV = ""
        If ownExpr <> "" Then ownFlagV = rs("ownFlag") & ""
        rowMap(CLng(rs("id"))) = Array(rs("id"), rs("DocTitle") & "", rs("Docdata") & "", rs("gjdata") & "", rs("Reporter") & "", rs("typeNum") & "", rs("reporterName") & "", ownFlagV)
        rs.MoveNext
    Loop
    rowOrder = Split(pageIds, ",")
    ' 预取走 G3DB（g3conn.asp），查询失败回退 ADODB——预取失败时 tagMap/
    ' extraMap 留空，列表按既有降级语义仅显示主记者
    ' 徽章按分类区分：类型标签（kind=2，一稿一个）带图标 + tag-type 描边类，
    ' 专栏标签（kind=3，可多个）保留纯色底——kind 列未就绪时全部按专栏渲染
    Dim kindSql
    If TagKindReady() Then
        kindSql = "t.kind+0 AS kN"
    Else
        kindSql = "3 AS kN"
    End If
    Set rsT = Nothing
    If g3Ready Then Set rsT = g3.Query("SELECT dt.doc_id, t.name, t.color, " & kindSql & " FROM doc_tags dt" & _
                           " INNER JOIN tags t ON dt.tags_id = t.id" & _
                           " WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    ' Not g3Ready 前置：g3Ready=False 时 rsT 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
    If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute("SELECT dt.doc_id, t.name, t.color, " & kindSql & " FROM doc_tags dt" & _
                           " INNER JOIN tags t ON dt.tags_id = t.id" & _
                           " WHERE dt.doc_id IN (" & pageIds & ") ORDER BY dt.doc_id, t.id")
    Do While Not rsT.EOF
        curId = CLng(rsT("doc_id"))
        curHtml = ""
        If tagMap.Exists(curId) Then curHtml = tagMap(curId)
        If CLng("0" & (rsT("kN") & "")) = 2 Then
            curHtml = curHtml & "<span class=""tag has-icon tag-badge tag-type"" style=""background:" & TagColor(rsT("color") & "") & """ title=""类型标签""><i data-lucide=""tag""></i>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
        Else
            curHtml = curHtml & "<span class=""tag has-icon tag-badge tag-col"" style=""background:" & TagColor(rsT("color") & "") & """ title=""专栏标签""><i data-lucide=""hash""></i>" & Server.HTMLEncode(rsT("name") & "") & "</span> "
        End If
        tagMap(curId) = curHtml
        rsT.MoveNext
    Loop
    rsT.Close
    Set rsT = Nothing
    If ScoreReady() Then
        Set rsT = Nothing
        If g3Ready Then Set rsT = g3.Query("SELECT dr.doc_id, u.username AS rname FROM doc_reporters dr" & _
                               " INNER JOIN oauser u ON u.id = dr.user_id" & _
                               " INNER JOIN doc d ON d.id = dr.doc_id" & _
                               " WHERE dr.doc_id IN (" & pageIds & ") AND dr.user_id <> d.Reporter" & _
                               " ORDER BY dr.doc_id, dr.user_id")
        If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute("SELECT dr.doc_id, u.username AS rname FROM doc_reporters dr" & _
                               " INNER JOIN oauser u ON u.id = dr.user_id" & _
                               " INNER JOIN doc d ON d.id = dr.doc_id" & _
                               " WHERE dr.doc_id IN (" & pageIds & ") AND dr.user_id <> d.Reporter" & _
                               " ORDER BY dr.doc_id, dr.user_id")
        Do While Not rsT.EOF
            curId = CLng(rsT("doc_id"))
            If extraMap.Exists(curId) Then
                extraMap(curId) = extraMap(curId) & "、" & Server.HTMLEncode(rsT("rname") & "")
                extraCnt(curId) = extraCnt(curId) + 1
            Else
                extraMap(curId) = Server.HTMLEncode(rsT("rname") & "")
                extraCnt(curId) = 1
            End If
            rsT.MoveNext
        Loop
        rsT.Close
        Set rsT = Nothing
    End If
End If
rs.Close
Set rs = Nothing

' 平台标签显示名/配色（site_settings，实现见 platcfg.asp）：搜索结果「类型」列的
' 平台徽章与「标签」列的类型/专栏徽章同构渲染（名称/配色取平台配置，改后立即生效）
Dim pltArr
pltArr = PlatCfg()

' 批量挂接候选标签（仅编辑/管理员；kind：2 类型 / 3 专栏，平台标签不参与挂接）。
' 与稿件库（gjgl.asp）同款：类型标签每稿 1 个（挂接即替换原有），专栏标签可多个；
' 上限 200 条，kind 列未就绪时全部按专栏列出；选项 HTML 在此拼装（空组不渲染）
Dim tgIds, tgNames, tgKinds, tgCnt, tgOptHtml, tgI, tgPass, tgKn, tgBlock
Dim tgSql
tgCnt = 0
tgOptHtml = ""
ReDim tgIds(199)
ReDim tgNames(199)
ReDim tgKinds(199)
If Session("jb") = "bj" Or Session("jb") = "admin" Then
    If TagKindReady() Then
        tgSql = "SELECT id, name, kind+0 AS kN FROM tags WHERE kind IN (2,3) ORDER BY kind, name LIMIT 200"
    Else
        tgSql = "SELECT id, name, 3 AS kN FROM tags ORDER BY name LIMIT 200"
    End If
    On Error Resume Next
    Err.Clear
    Set rsT = Nothing
    If g3Ready Then
        Set rsT = g3.Query(tgSql)
    End If
    If IsEmpty(rsT) Then
        If adodbMode <> "off" Then
            Set rsT = conn.Execute(tgSql)
        End If
    End If
    If Err.Number = 0 Then
        If Not IsEmpty(rsT) Then
            Do While Not rsT.EOF
                If tgCnt > 199 Then Exit Do
                tgIds(tgCnt) = CLng(rsT("id") & "")
                tgNames(tgCnt) = rsT("name") & ""
                tgKinds(tgCnt) = CLng("0" & (rsT("kN") & ""))
                If tgKinds(tgCnt) <> 2 Then tgKinds(tgCnt) = 3
                tgCnt = tgCnt + 1
                rsT.MoveNext
            Loop
            rsT.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
    For tgPass = 0 To 1
        If tgPass = 0 Then
            tgKn = 2
        Else
            tgKn = 3
        End If
        tgBlock = ""
        For tgI = 0 To tgCnt - 1
            If tgKinds(tgI) = tgKn Then
                tgBlock = tgBlock & "<option value=""" & tgIds(tgI) & """ data-kind=""" & tgKn & """>" & Server.HTMLEncode(tgNames(tgI)) & "</option>"
            End If
        Next
        If tgBlock <> "" Then
            If tgKn = 2 Then
                tgOptHtml = tgOptHtml & "<optgroup label=""类型标签（每稿 1 个）"">" & tgBlock & "</optgroup>"
            Else
                tgOptHtml = tgOptHtml & "<optgroup label=""专栏标签（可多个）"">" & tgBlock & "</optgroup>"
            End If
        End If
    Next
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "稿件搜索" %>
<!--#include file="pagehead.asp"-->

</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head">
      <h1 class="title is-4">稿件搜索</h1>
      <% ' 列表为空时不渲染批量工具条（无行可选）；批量模式由 js/batchdl.js 驱动 %>
      <%If totalRecords > 0 Then%>
      <div class="page-head-actions">
          <% ' 常态：批量操作入口；批量模式（body.bd-mode）下整组隐藏 %>
          <div class="buttons mb-0" id="bdNormal">
            <button type="button" class="button" id="bdEnter" title="进入批量模式：勾选或按 ID 段选择稿件，可打包下载；编辑/管理员还可批量挂接标签">
              <span class="icon is-small"><i data-lucide="layers"></i></span><span>批量操作</span>
            </button>
          </div>
          <% ' 批量模式工具条：确认/取消 + ID 段加入（默认隐藏，body.bd-mode 时显示） %>
          <div class="buttons mb-0 is-hidden" id="bdBar">
            <span class="tag is-info is-light" id="bdCount">已选 0 篇</span>
            <input class="input is-small bd-id-input" id="bdFrom" type="number" min="1" placeholder="起始ID" aria-label="起始记录号">
            <span class="has-text-grey is-size-7">–</span>
            <input class="input is-small bd-id-input" id="bdTo" type="number" min="1" placeholder="截止ID" aria-label="截止记录号">
            <button type="button" class="button is-small" id="bdRange" title="将记录号区间内的稿件加入选择（含未在当前页显示的记录）">加入ID段</button>
            <% ' 分组分隔：选择控制 │ 稿件输出 │ 标签挂接 │ 退出 %>
            <span class="bd-divider" aria-hidden="true"></span>
            <button type="button" class="button is-small is-link" id="bdGo" title="将选中稿件打包为 zip（每篇一个 doc）">
              <span class="icon is-small"><i data-lucide="download"></i></span><span>确认下载</span>
            </button>
            <% ' 批量挂接标签：编辑/管理员专用；候选按 kind 分组（类型每稿 1 个、挂接即替换原有；专栏可多个）；
               ' 全站尚无标签（或候选查询失败）时不渲染本组 %>
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
<%If tgCnt > 0 Then%>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="select is-small" title="批量挂接标签：类型标签每稿仅 1 个（挂接即替换原有），专栏标签可多个（已挂接的自动跳过）">
              <select id="bdTagPick" aria-label="选择要挂接的标签">
                <option value="0">挂接标签…</option>
<%=tgOptHtml%>
              </select>
            </span>
            <% ' 非主要操作统一用默认（带外阴影）中性按钮，与稿件库/串联单工具条一致：
               ' 仅「确认下载」为实心主操作；避免 is-link is-light 被 Bulma 覆盖为浅蓝无阴影 %>
            <button type="button" class="button is-small" id="bdTagGo" title="将选中稿件挂接为所选标签">
              <span class="icon is-small"><i data-lucide="tag"></i></span><span>挂接标签</span>
            </button>
<%End If%>
<%End If%>
            <span class="bd-divider" aria-hidden="true"></span>
            <button type="button" class="button is-small" id="bdCancel">取消</button>
          </div>
      </div>
      <%End If%>
    </div>

    <form action="search.asp?ssxs=shi" method="post" onsubmit="if (!jcDoc()) return false; showPageLoading('正在检索…');">
      <div class="box">
        <!-- 主搜索：标题 / 正文内容模糊搜索（正文已迁移为 HTML 长文本，支持 LIKE 命中） -->
        <div class="field has-addons">
          <div class="control is-expanded">
            <input class="input is-medium" type="text" name="keyword" value="<%=Server.HTMLEncode(Session("SearchKw") & "")%>" placeholder="输入关键字，默认匹配标题与正文；高级筛选可限定范围">
          </div>
          <div class="control">
            <% ' is-hidden-mobile：移动端按钮只留图标省宽度；aria-label 补足可访问性 %>
            <button class="button is-link is-medium" type="submit" aria-label="搜索"><span class="icon is-small"><i data-lucide="search"></i></span><span class="is-hidden-mobile">搜索</span></button>
          </div>
        </div>

        <!-- 检索范围提示：记者限定为本人上稿与参与合作的稿件（与列表页口径一致），编辑/管理员为全站 -->
        <div class="is-flex is-flex-wrap-wrap is-align-items-center mb-1">
          <span class="icon is-small has-text-grey mr-1"><i data-lucide="scan-search"></i></span>
          <span class="is-size-7 has-text-grey mr-1">检索范围：</span>
          <%If Session("jb") = "jz" Then%>
          <span class="tag is-info is-light">全站稿件 · 本人稿件可编辑，他人稿件仅可预览</span>
          <%Else%>
          <span class="tag is-info is-light">全站全部稿件</span>
          <%End If%>
        </div>

        <!-- 高级筛选：关键字范围 / 记者 / 类型 / 标签 / 日期条件，默认折叠（原生 details 元素，无需 JS）；
              任一高级条件生效时自动展开，翻页后保持回显 -->
        <details class="mt-3"<%If hasAdvanced Then%> open<%End If%>>
          <summary class="has-text-link is-unselectable" style="cursor:pointer;">高级筛选</summary>
          <% ' 不加 is-mobile：移动端各筛选字段整行堆叠（触控更友好），≥平板维持多列网格 %>
          <div class="columns is-multiline mt-2">
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">关键字范围</label>
              <div class="control select is-small" style="width:100%;">
                <select name="scope" style="width:100%;">
                  <option value=""<%If (Session("SearchScope") & "") = "" Then%> selected<%End If%>>全部（标题+正文）</option>
                  <option value="title"<%If (Session("SearchScope") & "") = "title" Then%> selected<%End If%>>仅标题</option>
                  <option value="content"<%If (Session("SearchScope") & "") = "content" Then%> selected<%End If%>>仅正文</option>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">记者名称</label>
              <div class="control"><input class="input is-small" type="text" name="jzmc" value="<%=Server.HTMLEncode(Session("SearchJzmc") & "")%>"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">稿件类型</label>
              <div class="control select is-small" style="width:100%;">
                <select name="docType" style="width:100%;">
                  <option value=""<%If (Session("SearchDocType") & "") = "" Then%> selected<%End If%>>全部</option>
                  <option value="0"<%If (Session("SearchDocType") & "") = "0" Then%> selected<%End If%>>标准稿件</option>
                  <option value="1"<%If (Session("SearchDocType") & "") = "1" Then%> selected<%End If%>>新媒</option>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">标签</label>
              <div class="control select is-small" style="width:100%;">
                <select name="tagid" style="width:100%;">
                  <option value=""<%If (Session("SearchTagid") & "") = "" Then%> selected<%End If%>>全部</option>
<%
' 全站标签供下拉筛选（选中态回显：与会话回显键 tagid 一致时加 selected）
Set rsT = Nothing
If g3Ready Then Set rsT = g3.Query("SELECT id, name FROM tags ORDER BY id ASC")
If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute("SELECT id, name FROM tags ORDER BY id ASC")
Do While Not rsT.EOF
    optSel = ""
    If (Session("SearchTagid") & "") = CStr(CLng(rsT("id"))) Then optSel = " selected"
    Response.Write "<option value=""" & CLng(rsT("id")) & """" & optSel & ">" & Server.HTMLEncode(rsT("name") & "") & "</option>"
    rsT.MoveNext
Loop
rsT.Close
Set rsT = Nothing
%>
                </select>
              </div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">播出时间</label>
              <div class="control"><input class="input is-small" type="date" name="gjdata" value="<%=Server.HTMLEncode(Session("SearchGjdata") & "")%>"></div>
            </div>
          </div>
          <div class="column is-3">
            <div class="field">
              <label class="label is-small">提交时间</label>
              <div class="control"><input class="input is-small" type="date" name="docdata" value="<%=Server.HTMLEncode(Session("SearchDocdata") & "")%>"></div>
            </div>
          </div>
          <div class="column is-6">
            <div class="field">
              <label class="label is-small">提交时间段</label>
              <div class="control is-flex is-align-items-center">
                <input class="input is-small" type="date" name="docdataks" id="docdataks" value="<%=Server.HTMLEncode(Session("SearchDocdataks") & "")%>">
                <span class="mx-2">--</span>
                <input class="input is-small" type="date" name="docdatajs" id="docdatajs" value="<%=Server.HTMLEncode(Session("SearchDocdatajs") & "")%>">
              </div>
            </div>
          </div>
          </div>
          <div class="field is-grouped">
            <div class="control"><button class="button is-link" type="submit">应用筛选</button></div>
            <div class="control"><button class="button" type="reset">重置条件</button></div>
          </div>
        </details>
      </div>
    </form>

    <%If totalRecords > 0 Then%>
    <% ' mt-5：box 是 form 内最后子元素拿不到 Bulma 的底边距，结果区（卡片/表格）统一与空态卡同款 24px 呼吸间距 %>
    <div class="table-container mt-5">
    <% ' is-card-list：≤768px 由 site.css §22.4 转为卡片式列表（隐藏标头，td 显示 data-label 字段名） %>
    <table class="table is-fullwidth is-striped is-hoverable is-narrow is-card-list">
    <thead>
    <tr>
      <% ' 批量选择列：默认隐藏，批量模式（body.bd-mode）下由 site.css §25 显示 %>
      <th class="bd-cell"></th>
      <th>记录号</th>
      <th>稿件标题</th>
      <th>平台</th>
      <th>标签</th>
      <th>记者</th>
      <th>播出时间</th>
      <th>提交时间</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    For Each rid In rowOrder
        ' 行字段来自首遍收集的 rowMap（两路一致），归一化逻辑与旧版逐行读取相同
        rowArr = rowMap(CLng(rid))
        rowId       = rowArr(0)
        docTitle    = rowArr(1)
        docSubmit   = FmtDateTime(rowArr(2))
        docPlay     = FormatPlayDate(rowArr(3) & "")
        docReporter = rowArr(6)
        If docReporter = "" Then docReporter = "未知记者"
        ' 稿件类型：0=标准稿件 1=新媒（历史行 NULL 视为标准）
        docType = rowArr(5)
        If docType = "" Then
            docType = 0
        Else
            docType = CLng(docType)
        End If
        If docType <> 0 And docType <> 1 Then docType = 0
    %>
    <tr>
      <td class="bd-cell" data-label="选择"><input type="checkbox" class="bd-cb" value="<%=rowId%>" aria-label="选择稿件 <%=Server.HTMLEncode(CutText(docTitle, 20))%>"></td>
      <td class="td-nowrap" data-label="记录号"><%=rowId%></td>
      <td class="td-title" data-label="稿件标题" title="<%=Server.HTMLEncode(docTitle)%>"><%=CutText(docTitle, 20)%></td>
      <td class="td-tags" data-label="平台"><%
          ' 平台徽章（派生自 doc.type）：与标签徽章同构，仅换分类图标
          ' （标准=tv / 新媒=smartphone），名称与底色取平台配置
          If docType = 1 Then
              Response.Write "<span class=""tag has-icon tag-badge tag-pf"" style=""background:" & TagColor(pltArr(3)) & """ title=""平台标签""><i data-lucide=""smartphone""></i>" & Server.HTMLEncode(pltArr(2) & "") & "</span>"
          Else
              Response.Write "<span class=""tag has-icon tag-badge tag-pf"" style=""background:" & TagColor(pltArr(1)) & """ title=""平台标签""><i data-lucide=""tv""></i>" & Server.HTMLEncode(pltArr(0) & "") & "</span>"
          End If
      %></td>
      <td class="td-tags" data-label="标签"><%
          ' 标签：当页一次性预取（tagMap，doc_id → 已转义徽章 HTML），渲染时查
          ' 内存即可——不再逐行发查询（原实现一页 20 行即 20 次数据库往返）
          docTags = ""
          If tagMap.Exists(CLng(rowId)) Then docTags = tagMap(CLng(rowId))
          Response.Write docTags
      %></td>
      <td data-label="记者"><%=CutText(docReporter, 20)%><%
          ' 合作记者数字徽章（与 gjgl.asp 同款）：悬停显示名单
          If extraCnt.Exists(CLng(rowId)) Then
              Response.Write " <span class=""tag has-icon is-link is-light"" title=""合作记者：" & extraMap(CLng(rowId)) & """><i data-lucide=""users""></i>+" & extraCnt(CLng(rowId)) & "</span>"
          End If
      %></td>
      <td class="td-nowrap" data-label="播出时间"><%=CutText(docPlay, 20)%></td>
      <td class="td-nowrap" data-label="提交时间"><%=CutText(docSubmit, 20)%></td>
      <td class="td-actions">
        <%If Session("jb") = "jz" Then%>
            <%If ownExpr = "" Then
                ' 绑定表缺失兜底：仅主记者本人可编辑
                isOwn = (rowArr(4) & "" = ownUidS)
              Else
                isOwn = (rowArr(7) & "" = "1")
              End If
              If isOwn Then%>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
            <%Else%>
        <button type="button" class="button is-small is-info is-light" data-t="<%=Server.HTMLEncode(docTitle)%>" onclick="pvOpen(<%=rowId%>, this.getAttribute('data-t'));">
          <span class="icon is-small"><i data-lucide="eye"></i></span><span>预览</span>
        </button>
            <%End If%>
        <%Else%>
        <a class="button is-small is-link is-light" href="DocEdit.asp?id=<%=rowId%>" target="_blank"><span class="icon is-small"><i data-lucide="square-pen"></i></span><span>编辑</span></a>
        <%If Session("jb") = "admin" Or Session("jb") = "bj" Then%>
        <a class="button is-small is-danger is-light" href="deldoc.asp?id=<%=rowId%>" data-confirm="确定删除该稿件吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
        <%End If%>
        <%End If%>
      </td>
    </tr>
    <%
    Next
    %>
    </tbody>
    </table>
    </div>
    <%
    ShowNavBar()
    %>
    <%Else%>
    <div class="box has-text-centered py-5 mt-5">
      <span class="icon is-large has-text-warning"><i data-lucide="scan-search"></i></span>
      <h2 class="title is-5 mt-3 mb-1">没有符合条件的稿件</h2>
      <p class="help mb-0">试试调整或清除检索条件，也可以创建新稿件。</p>
      <div class="buttons is-centered mt-4 mb-1">
        <a class="button is-link" href="search.asp">
          <span class="icon is-small"><i data-lucide="filter-x"></i></span><span>清除条件</span>
        </a>
        <a class="button" href="DocEdit.asp">
          <span class="icon is-small"><i data-lucide="upload"></i></span><span>上传稿件</span>
        </a>
      </div>
    </div>
    <%
    End If
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    %>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
<!-- 只读预览浮窗（借鉴计分页预览）：记者查看非本人稿件内容；
     sandbox 置空禁用脚本，正文任何脚本均不可执行 -->
<div class="modal" id="pvModal">
  <div class="modal-background" onclick="pvClose();"></div>
  <div class="modal-card">
    <header class="modal-card-head">
      <p class="modal-card-title is-size-6" id="pvTitle">稿件预览</p>
      <button type="button" class="delete" aria-label="关闭" onclick="pvClose();"></button>
    </header>
    <section class="modal-card-body p-0">
      <div class="notification is-info is-light py-1 px-3 mb-0 is-size-7">当前为只读预览：该稿件非本人上稿或参与合作，仅可查看内容，不能修改。</div>
      <iframe id="pvFrame" class="preview-frame" title="稿件内容预览" sandbox=""></iframe>
    </section>
  </div>
</div>
<script src="js/search.js"></script>
<% ' 批量模式（多选 → 打包下载 / 批量挂接标签）：与稿件库共用同一脚本 %>
<script src="js/batchdl.js?v=20261013"></script>

</body>
</html>
<%
' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    base = "search.asp?sffy=shi&iPageNum="
    Response.Write "<nav class=""level""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & base & "1"">首页</a><a class=""button is-small"" href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>
