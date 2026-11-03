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
Dim kw, kwLike, kwScope, jzmc, gjdata, docdataks, docdatajs, tagid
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
' 【为何用纯字符扫描而非 RegExp】本函数位于**每次关键字检索的必经路径**
' （kwLike = SqlLike(StripSpace(kw))），而引擎在并发下会间歇性 CreateObject 失败
' （Invalid class string 0x800401E3，引擎级；见项目记忆 09-20 条，当时修法即「重试 + 避免频繁创建」）。
' 每请求创建一个 COM 对象等于给该风险开一扇常开门，故改回纯字符扫描——
' 09-24 探针已实证与 RegExp 版等价（剥离半角 \t\n\v\f\r 空格 与 全角 U+3000），
' 与 SQL 侧 DocPlain 的剥离口径一致
Function StripSpace(ByVal s)
    Dim t, i, c, out
    t = s & ""
    out = ""
    For i = 1 To Len(t)
        c = AscW(Mid(t, i, 1))
        If c <> 9 And c <> 10 And c <> 11 And c <> 12 And c <> 13 And c <> 32 And c <> &H3000 Then
            out = out & Mid(t, i, 1)
        End If
    Next
    StripSpace = out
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

' 构建查询条件（**条件一律来自 URL，不再寄存 Session**）：
'   原实现把条件逐键写入 Session("SearchKw") 等，而翻页链接只带 iPageNum——于是
'   同一账号开多个标签页各搜一套条件时会互相覆盖（后一次提交冲掉前一次），
'   刷新/收藏/把结果链接发给同事也全部失效（实测确认的缺陷）。
'   现在：表单改 GET，条件随 URL 往返 → 多标签页天然独立、URL 可刷新/收藏/分享、
'   浏览器后退回到上一次结果；服务端每次请求按 URL 重建 WHERE/ORDER（无状态、可重复）。
'   提交标记 ssxs=shi：空条件提交＝浏览全部稿件（原语义）；无标记的直接访问＝无结果。
'   兼容：历史书签里的翻页串 sffy=shi 同样视为已提交，不至于变成空结果。
' —— URL 是不可信输入：短串统一 Trim；日期走白名单校验（值会进 SQL 字面量）；
'    自身链接用的规范串统一 URL 编码（同时消掉写进 HTML 属性/JS 字符串的引号越界）。
Dim qsKw, qsScope, qsJzmc, qsType, qsTag, qsGj, qsKs, qsJs, qsSub, qsSwap
Dim advCnt, tgKnCur, tgKn2, tplQ

' —— 部署瞬时护栏：**旧标签页**里的检索表单仍是 POST（action=search.asp?ssxs=shi）——
' 条件在表单体而不在 URL，按新逻辑会被当成「空条件提交」而列出全部稿件。
' 故识别到「POST + ssxs=shi」即把表单值整理成规范 GET 串 302 过去（POST/Redirect/GET），
' 用户不刷新旧页面也能拿到正确结果；表单值同样走白名单/日期校验后才进入跳转串。
If Request.ServerVariables("REQUEST_METHOD") = "POST" And Trim(Request.Form("ssxs") & "") = "shi" Then
    Dim lgQs, lgV
    lgQs = "ssxs=shi"
    lgV = Trim(Request.Form("keyword") & "")
    If lgV <> "" Then lgQs = lgQs & "&keyword=" & Server.URLEncode(lgV)
    lgV = Trim(Request.Form("scope") & "")
    If lgV = "title" Or lgV = "content" Then lgQs = lgQs & "&scope=" & lgV
    lgV = Trim(Request.Form("jzmc") & "")
    If lgV <> "" Then lgQs = lgQs & "&jzmc=" & Server.URLEncode(lgV)
    lgV = Trim(Request.Form("docType") & "")
    If lgV = "0" Or lgV = "1" Then lgQs = lgQs & "&docType=" & lgV
    lgV = Trim(Request.Form("tagid") & "")
    If QsDigits(lgV) Then lgQs = lgQs & "&tagid=" & lgV
    lgV = DateOk(Request.Form("gjdata") & "")
    If lgV <> "" Then lgQs = lgQs & "&gjdata=" & lgV
    lgV = DateOk(Request.Form("docdata") & "")
    If lgV <> "" Then lgQs = lgQs & "&docdata=" & lgV
    lgV = DateOk(Request.Form("docdataks") & "")
    If lgV <> "" Then lgQs = lgQs & "&docdataks=" & lgV
    lgV = DateOk(Request.Form("docdatajs") & "")
    If lgV <> "" Then lgQs = lgQs & "&docdatajs=" & lgV
    ' —— 早退前必须关连接 ——
    ' 本页第 2-6 行的 include 已打开 G3DB/ADODB 连接，而引擎不因请求结束自动归还池连接；
    ' 「早退路径不 Close」是项目记忆里查实过的根因（连接池滞留 → 顶到 max_connections → 全站 60s Deadline）。
    ' 写法与页尾收尾一致
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    Response.Redirect "search.asp?" & lgQs & "&iPageNum=1"
    Response.End
End If

Function QsGet(ByVal qName)
    QsGet = Trim(Request.QueryString(qName) & "")
End Function

' 纯数字校验（项目既有口径：^[0-9]{1,9}$，与 DocIdLng 一致）
' 纯字符扫描（不建 RegExp 对象，理由同 StripSpace：热路径避开创 COM 的并发风险）
Function QsDigits(ByVal s)
    Dim t, i, c
    t = Trim(s & "")
    QsDigits = False
    If t = "" Or Len(t) > 9 Then Exit Function
    For i = 1 To Len(t)
        c = AscW(Mid(t, i, 1))
        If c < 48 Or c > 57 Then Exit Function
    Next
    QsDigits = True
End Function

' 日期校验：只接受真实存在的 YYYY-MM-DD——先逐字符判形状（10 位、第 5/8 位为 '-'、
' 其余为 ASCII 数字；全角数字、科学计数法等写法自然被挡），再用 DateSerial 往返比对挡越界值
' （02-31 会被正规化为 03-03，比对不等即判非法）；不合法一律当未填。
' 传字符串而非参数名：URL 路径与本页下文的「旧标签页 POST 桥」共用同一口径。
' 同样用纯字符扫描（不建 RegExp 对象，理由同 StripSpace）
Function DateOk(ByVal t)
    Dim i, c, y, m, d, dd
    DateOk = ""
    t = Trim(t & "")
    If Len(t) <> 10 Then Exit Function
    For i = 1 To 10
        c = AscW(Mid(t, i, 1))
        If i = 5 Or i = 8 Then
            If c <> 45 Then Exit Function          ' 必须是 '-'
        ElseIf c < 48 Or c > 57 Then
            Exit Function
        End If
    Next
    y = CLng(Left(t, 4))
    m = CLng(Mid(t, 6, 2))
    d = CLng(Right(t, 2))
    If y >= 1900 And y <= 2200 Then
        dd = DateSerial(y, m, d)
        If Year(dd) = y And Month(dd) = m And Day(dd) = d Then DateOk = t
    End If
End Function

' 自身链接（分页、行内删除回跳）用的规范查询串：只列非空条件，值统一 URL 编码
Function QsCrit()
    Dim p
    p = "ssxs=shi"
    If qsKw <> "" Then p = p & "&keyword=" & Server.URLEncode(qsKw)
    If qsScope <> "" Then p = p & "&scope=" & Server.URLEncode(qsScope)
    If qsJzmc <> "" Then p = p & "&jzmc=" & Server.URLEncode(qsJzmc)
    If qsType <> "" Then p = p & "&docType=" & Server.URLEncode(qsType)
    If qsTag <> "" Then p = p & "&tagid=" & Server.URLEncode(qsTag)
    If qsGj <> "" Then p = p & "&gjdata=" & Server.URLEncode(qsGj)
    If qsKs <> "" Then p = p & "&docdataks=" & Server.URLEncode(qsKs)
    If qsJs <> "" Then p = p & "&docdatajs=" & Server.URLEncode(qsJs)
    QsCrit = p
End Function

' 排序参数后缀：默认（相关度）时不写 sort/dir，URL 保持干净；
' 分页链接与删除回跳都带上它，翻页/回跳后排序不丢
Function SortSuffix()
    If sortKey = "" Then
        SortSuffix = ""
    Else
        SortSuffix = "&sort=" & sortKey & "&dir=" & sortDir
    End If
End Function

' 读参数并就地归一化：白名单外的取值一律归位为「全部」/丢弃，进 SQL 前即已安全
qsKw = QsGet("keyword")
qsScope = QsGet("scope")
If qsScope <> "title" And qsScope <> "content" Then qsScope = ""
qsJzmc = QsGet("jzmc")
qsType = QsGet("docType")
If qsType <> "0" And qsType <> "1" Then qsType = ""
' 标签 id：按项目既有口径 ^[0-9]{1,9}$ 校验（比 IsNumeric 更严——全角数字、
' 科学计数法等写法一律丢弃），保证进 SQL 的只有纯数字
qsTag = QsGet("tagid")
If Not QsDigits(qsTag) Then qsTag = ""
qsGj = DateOk(QsGet("gjdata"))
' 提交时间：**单一区间**——原先「提交时间」（单日，LIKE 匹配）与「提交时间段」（区间）
' 两个控件语义重叠（单日 ⊂ 区间），合并为一个区间；可只填一端（单日即两端同日），
' 两端颠倒时自动对调。旧链接里的 docdata 参数保留兼容：按「单日」并入区间
qsKs = DateOk(QsGet("docdataks"))
qsJs = DateOk(QsGet("docdatajs"))
If qsKs = "" And qsJs = "" Then
    qsKs = DateOk(QsGet("docdata"))
    qsJs = qsKs
End If
If qsKs <> "" And qsJs <> "" And qsKs > qsJs Then
    qsSwap = qsKs
    qsKs = qsJs
    qsJs = qsSwap
End If
qsSub = (QsGet("ssxs") = "shi" Or QsGet("sffy") = "shi")

' —— 排序（URL 参数 sort / dir，白名单）——
' 「筛选」决定看哪些、「排序」决定先看哪个，语义正交；为免入口繁复，排序只提供收敛的
' 几项（相关度·记录号·播出时间·提交时间·记者），且**不做列头排序**——≤768px 表格会变
' 卡片列表、表头隐藏，列头排序在移动端不可用。
' 方向由单参数 dir 控制（只认 asc/desc，其余归位 desc）；NULL 值恒排最后（(x IS NULL) 前置键）。
' sort 为空（或非白名单值）＝默认：搜索页为「相关度」，稿件库为记录号倒序。
Dim sortKey, sortDir
sortKey = QsGet("sort")
sortDir = QsGet("dir")
If sortDir <> "asc" Then sortDir = "desc"
If sortKey <> "id" And sortKey <> "play" And sortKey <> "submit" And sortKey <> "reporter" Then sortKey = ""

' 局部刷新模式（ajax=1）：只输出结果区（#srResult），不输出外壳（head/nav/工具条/检索面板/脚本）。
' 供 js/search.js 在「筛选、翻页、即时检索」时 fetch 同一 URL 的结果区做替换——条件本就随
' URL 往返，故 AJAX 只是换一种取数方式，服务端不必有第二套查询逻辑（避免双份实现漂移）。
' 额外要求请求头 X-SR-Part: 1（前端 fetch 自带）：既防「有人在地址栏手改 ajax=1 只拿到半截页」，
' 也让片段模式永远不会经浏览器历史/书签复现
Dim ajaxReq
ajaxReq = (QsGet("ajax") = "1" And Trim(Request.ServerVariables("HTTP_X_SR_PART") & "") = "1")

If qsSub Then
    strWhere = " WHERE 1=1"
    kw = qsKw
    kwLike = SqlLike(StripSpace(kw))
    ' 关键字范围：title=仅标题 content=仅正文 其余（含空）=标题与正文都筛；
    ' 白名单外的值一律归位为「全部」
    kwScope = qsScope & ""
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
    jzmc = SqlStr(qsJzmc & "")
    If jzmc <> "" Then strWhere = strWhere & " AND Reporter IN (SELECT id FROM oauser WHERE username='" & jzmc & "')"
    ' 标签筛选：选中的标签须挂在该稿件上（doc_tags 关联子查询；
    ' doc_tags 无 id 列，外层 id 无歧义）
    tagid = qsTag & ""
    If tagid <> "" And IsNumeric(tagid) Then strWhere = strWhere & " AND d.id IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & CLng(tagid) & ")"
    ' 稿件类型筛选：0=标准稿件 1=新媒
    tagid = qsType & ""
    If tagid = "0" Or tagid = "1" Then strWhere = strWhere & " AND d.type=" & tagid
    gjdata = SqlStr(qsGj & "")
    If gjdata <> "" Then strWhere = strWhere & " AND gjdata='" & gjdata & "'"
    ' 提交时间区间：两端各自独立生效（只填一端即按该端起算/截止）。
    ' 提交时间为 datetime（保存时写入含时刻的 Now()）：结束边界用「次日零点前开区间」
    ' 而非 <= 当日零点，否则截止日当天提交的稿件会被整批漏掉
    docdataks = SqlStr(qsKs & "")
    docdatajs = SqlStr(qsJs & "")
    If docdataks <> "" Then strWhere = strWhere & " AND Docdata >= '" & docdataks & " 00:00:00'"
    If docdatajs <> "" Then strWhere = strWhere & " AND Docdata < DATE_ADD('" & docdatajs & "', INTERVAL 1 DAY)"
    ' 排序：默认「相关度」——范围含标题（全部）时标题命中的稿件优先于仅正文命中
    ' （判定口径与 WHERE 一致）；仅标题/仅正文时优先级无意义，直接按 id 倒序。
    ' 显式选了其他键（sortKey 非空）则按该键排，相关度不再参与（避免两套顺序叠加）。
    ' 排序与条件同源（都由 URL 重建），故各页顺序恒定，翻页不会出现同稿跨页漂移
    If sortKey = "play" Then
        strOrder = " ORDER BY (d.gjdata IS NULL) ASC, d.gjdata " & UCase(sortDir) & ", d.id DESC"
    ElseIf sortKey = "submit" Then
        strOrder = " ORDER BY (d.Docdata IS NULL) ASC, d.Docdata " & UCase(sortDir) & ", d.id DESC"
    ElseIf sortKey = "reporter" Then
        strOrder = " ORDER BY u.username " & UCase(sortDir) & ", d.id DESC"
    ElseIf sortKey = "id" Then
        strOrder = " ORDER BY d.id " & UCase(sortDir)
    Else
        strOrder = " ORDER BY d.id DESC"
        If kwLike <> "" And kwScope = "" Then
            strOrder = " ORDER BY (" & TitlePlainExpr() & " LIKE '%" & kwLike & "%') DESC, d.id DESC"
        End If
    End If
Else
    ' 未提交检索（直接访问，或点「清除条件」后进入）：沿用「未搜索不显示结果」
    strWhere = " WHERE 1=2"
    strOrder = " ORDER BY d.id DESC"
End If

' 兜底：条件串落空时安全归位为无结果（防「无 WHERE」意外返回全表）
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

' 高级筛选：生效条数（面板摘要显示「高级筛选（N）」——一眼看出里面有没有生效条件）
' 与自动展开标记（任一条件非空即展开）。提交时间区间整体算一条
advCnt = 0
If (qsJzmc & "") <> "" Then advCnt = advCnt + 1
If (qsType & "") <> "" Then advCnt = advCnt + 1
If (qsTag & "") <> "" Then advCnt = advCnt + 1
If (qsGj & "") <> "" Then advCnt = advCnt + 1
If (qsKs & "") <> "" Or (qsJs & "") <> "" Then advCnt = advCnt + 1
If (qsScope & "") <> "" Then advCnt = advCnt + 1
hasAdvanced = (advCnt > 0)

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
    Set rs = Crt("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If
If IsEmpty(rs) Then
    Set rs = Crt("ADODB.RecordSet")
    rs.Open strSql, conn, 1, 1
End If

' 当页数据一次性预取（消除逐行 N+1 查询，与 gjgl.asp 同款）：先收集当页 doc_id
' （自增主键，无注入面）。标签一条 IN 查询取回，聚合为 doc_id → 已转义徽章 HTML；
' 合作记者（绑定表中除主记者外）同样一条 IN 查询聚合为名单/人数——原实现每行
' 发一次标签查询，一页 20 行即 20 次数据库往返。绑定表缺失（ScoreReady 为 False）
' 或空结果集时跳过合作记者——记者列退化为仅主记者
Set rowMap = Crt("Scripting.Dictionary")
rowOrder = Array()
Set tagMap = Crt("Scripting.Dictionary")
Set extraMap = Crt("Scripting.Dictionary")
Set extraCnt = Crt("Scripting.Dictionary")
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
' 审播单模板选项（仅编辑/管理员；表可能尚未创建——OERN 兜底为空并回退默认模板；
' off 模式下绝不触 conn）——与稿件库同口径，供批量操作「审播单」组使用
Dim dfIds, dfNames, dfCnt
dfCnt = 0
ReDim dfIds(19)
ReDim dfNames(19)
If Session("jb") = "bj" Or Session("jb") = "admin" Then
    On Error Resume Next
    Err.Clear
    Set rsT = Nothing
    If g3Ready Then
        Set rsT = g3.Query("SELECT id, name FROM docform_tpl ORDER BY id LIMIT 20")
    End If
    If IsEmpty(rsT) Then
        If adodbMode <> "off" Then
            Set rsT = conn.Execute("SELECT id, name FROM docform_tpl ORDER BY id LIMIT 20")
        End If
    End If
    If Err.Number = 0 Then
        If Not IsEmpty(rsT) Then
            Do While Not rsT.EOF
                If dfCnt > 19 Then Exit Do
                dfIds(dfCnt) = CLng(rsT("id") & "")
                dfNames(dfCnt) = rsT("name") & ""
                dfCnt = dfCnt + 1
                rsT.MoveNext
            Loop
            rsT.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
End If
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
<% ' —— 外壳起点：局部刷新模式一律跳过（只留结果区 #srResult）—— %>
<%If Not ajaxReq Then%>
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
      <% ' 批量工具条：**外壳内恒定渲染**——局部刷新只替换 #srResult、不会重渲染外壳，
           ' 若按 totalRecords 决定「是否渲染」，则「从空结果变成有结果」时工具条永不出现
           ' （用户实测：只有整页刷新后才可能看到）。故始终输出、空结果时带 is-hidden，
           ' 之后由 js/batchdl.js 在 listlive:updated 时按结果区是否有行同步显隐。 %>
      <div class="page-head-actions">
          <% ' 常态：批量操作入口；批量模式（body.bd-mode）下整组隐藏 %>
          <div class="buttons mb-0<%If totalRecords = 0 Then%> is-hidden<%End If%>" id="bdNormal">
            <button type="button" class="button" id="bdEnter" title="进入批量模式：勾选或按 ID 段选择稿件，可打包下载、生成审播单；编辑/管理员还可批量挂接标签">
              <span class="icon is-small"><i data-lucide="layers"></i></span><span>批量操作</span>
            </button>
          </div>
          <% ' 批量模式工具条：确认/取消 + ID 段加入（默认隐藏，body.bd-mode 时显示） %>
          <% ' data-bd-store：跨页勾选的存储键（js/batchdl.js 按它把选择集存 sessionStorage，
             ' 翻页后自动恢复；退出批量模式即清空） %>
          <div class="buttons mb-0 is-hidden" id="bdBar" data-bd-store="search">
            <span class="tag is-info is-light" id="bdCount">已选 0 篇</span>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">选择</span>
            <input class="input is-small bd-id-input" id="bdFrom" type="number" min="1" placeholder="起始ID" aria-label="起始记录号">
            <span class="has-text-grey is-size-7">–</span>
            <input class="input is-small bd-id-input" id="bdTo" type="number" min="1" placeholder="截止ID" aria-label="截止记录号">
            <button type="button" class="button is-small" id="bdRange" title="将记录号区间内的稿件加入选择（含未在当前页显示的记录）">加入ID段</button>
            </span>
            <% ' 分组分隔：选择控制 │ 稿件输出 │ 标签挂接 │ 退出 %>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">导出</span>
            <button type="button" class="button is-small is-link" id="bdGo" title="将选中稿件打包为 zip（每篇一个 doc）">
              <span class="icon is-small"><i data-lucide="download"></i></span><span>确认下载</span>
            </button>
            </span>
            <% ' 批量挂接标签：编辑/管理员专用；候选按 kind 分组（类型每稿 1 个、挂接即替换原有；专栏可多个）；
               ' 全站尚无标签（或候选查询失败）时不渲染本组 %>
<%If Session("jb") = "bj" Or Session("jb") = "admin" Then%>
            <% ' 审播单：编辑/管理员专用（审签用表），模板可选，使用同一批选中稿件 %>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
              <span class="bd-group-label">审播单</span>
              <span class="select is-small" title="审播单模板（在「模板与栏目管理」中调整）">
                <select id="bdFormTpl" aria-label="审播单模板">
<%If dfCnt = 0 Then%>
                  <option value="0">默认模板</option>
<%
Else
    Dim dfI
    For dfI = 0 To dfCnt - 1
%>
                  <option value="<%=dfIds(dfI)%>"><%=Server.HTMLEncode(dfNames(dfI))%></option>
<%
    Next
End If%>
                </select>
              </span>
              <button type="button" class="button is-small" id="bdDocform" title="打开审播单打印视图：每页两篇（A5 对切），可直接打印或另存为 PDF">
                <span class="icon is-small"><i data-lucide="clipboard-check"></i></span><span>审播单打印/PDF</span>
              </button>
            </span>
<%If tgCnt > 0 Then%>
            <span class="bd-divider" aria-hidden="true"></span>
            <span class="bd-group">
            <span class="bd-group-label">标签</span>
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
            </span>
<%End If%>
<%End If%>
            <span class="bd-divider" aria-hidden="true"></span>
            <button type="button" class="button is-small" id="bdCancel">取消</button>
          </div>
      </div>
    </div>

    <% ' 检索条件随 URL 往返（GET）：多标签页各持一套条件、结果 URL 可刷新/收藏/分享。
       ' 注意 GET 表单会丢弃 action 上的查询串，故「已提交」标记与页码必须做成隐藏域：
       '   ssxs=shi → 空条件提交＝浏览全部稿件（与旧行为一致）
       '   iPageNum=1 → 改条件提交后回到第 1 页（否则可能带着旧页码）
       ' onsubmit 交给 js/search.js 的 srSubmit：有 JS 时局部刷新，无 JS 或脚本异常时
       ' 表单按原生 GET 提交（回退路径与改造前完全一致） %>
    <form id="srForm" action="search.asp" method="get" onsubmit="return listLiveSubmit(event);">
      <input type="hidden" name="ssxs" value="shi">
      <input type="hidden" name="iPageNum" value="1">
      <div class="box">
        <!-- 主搜索：标题 / 正文内容模糊搜索（正文已迁移为 HTML 长文本，支持 LIKE 命中） -->
        <div class="field has-addons">
          <div class="control is-expanded">
            <input class="input is-medium" type="text" name="keyword" value="<%=Server.HTMLEncode(qsKw)%>" placeholder="输入关键字（默认标题+正文，右侧可限定范围）">
          </div>
          <% ' 关键字范围：原是高级面板里的一项，与关键字分处两处（同一维度的两半）。
             ' 移到关键字右侧后语义完整、面板少一项，且改范围不必展开面板 %>
          <div class="control">
            <span class="select is-medium">
              <select name="scope" aria-label="关键字范围" title="关键字匹配范围：标题+正文 / 仅标题 / 仅正文">
                <option value=""<%If qsScope = "" Then%> selected<%End If%>>标题+正文</option>
                <option value="title"<%If qsScope = "title" Then%> selected<%End If%>>仅标题</option>
                <option value="content"<%If qsScope = "content" Then%> selected<%End If%>>仅正文</option>
              </select>
            </span>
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

        <!-- 高级筛选（原生 details，无需 JS）：按维度分组——平台·标签 / 记者 / 播出·提交时间；
              默认折叠，任一条件生效时自动展开并在摘要显示生效条数，翻页后保持回显 -->
        <details class="mt-3"<%If hasAdvanced Then%> open<%End If%>>
          <summary class="has-text-link is-unselectable" style="cursor:pointer;">高级筛选<%If advCnt > 0 Then%>（<%=advCnt%>）<%End If%></summary>
          <% ' 面板按维度分组排布：稿件属性（平台·标签）／人员（记者）／时间（播出·提交）。
             ' 关键字范围已移回关键字右侧（同一维度的两半不再分处两地）。
             ' 各选项均与实际数据联动：平台名取 site_settings（与列表徽章同一来源）、
             ' 标签按类型/专栏分组（与稿件库「挂接标签」下拉同口径）、记者取实际有稿件的账号 %>
          <% ' 排列方式：.sr-filters = 一行「组内紧凑、组间留白」的弹性行（见 css/site.css §30），
             ' 每个字段（.sr-field）宽度由内容决定、装不下自动折行；**刻意不用 Bulma 栅格**——
             ' 本仓库的 bulma 1.0.4 中 .columns 仅在 ≥769px 才是 flex（.columns:not(.is-desktop)），
             ' 更窄的视口会退化成 block、各列全宽纵向堆叠，且 1.0 已删除 .is-variable。
             ' 关键字范围已移回关键字行，此处只剩 记者 / 平台 / 标签 / 播出时间 / 提交区间 + 动作 %>
          <div class="sr-filters mt-2">
          <% ' 记者：原为自由文本输入（无法确认有效账号、无提示）→ 下拉，只列实际有稿件的账号 %>
          <div class="sr-field">
            <div class="field mb-0">
              <label class="label is-small" for="srJzmc">记者</label>
              <div class="control">
                <span class="select is-small is-fullwidth">
                  <select id="srJzmc" name="jzmc" title="按记者筛选（仅列出实际有稿件的账号）">
                    <option value=""<%If (qsJzmc & "") = "" Then%> selected<%End If%>>全部记者</option>
<%
Set rsT = Nothing
tplQ = "SELECT u.username, COUNT(*) AS c FROM doc d INNER JOIN oauser u ON u.id = d.Reporter GROUP BY u.username ORDER BY u.username LIMIT 300"
If g3Ready Then Set rsT = g3.Query(tplQ)
If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute(tplQ)
Do While Not rsT.EOF
    optSel = ""
    If (qsJzmc & "") = (rsT("username") & "") Then optSel = " selected"
    Response.Write "<option value=""" & Server.HTMLEncode(rsT("username") & "") & """" & optSel & ">" & Server.HTMLEncode(rsT("username") & "") & "（" & CLng(rsT("c") & "") & "）</option>"
    rsT.MoveNext
Loop
rsT.Close
Set rsT = Nothing
%>
                  </select>
                </span>
              </div>
            </div>
          </div>
          <% ' 平台：原名「稿件类型」——列表列名与徽章都叫「平台」，取值就是 doc.type；
             ' 选项文字改用实际平台名（管理端改名后筛选与列表同步） %>
          <div class="sr-field">
            <div class="field mb-0">
              <label class="label is-small" for="srPlat">平台</label>
              <div class="control">
                <span class="select is-small is-fullwidth">
                  <select id="srPlat" name="docType" title="按平台筛选（与列表「平台」列同源）">
                    <option value=""<%If (qsType & "") = "" Then%> selected<%End If%>>全部平台</option>
                    <option value="0"<%If (qsType & "") = "0" Then%> selected<%End If%>><%=Server.HTMLEncode(pltArr(0) & "")%></option>
                    <option value="1"<%If (qsType & "") = "1" Then%> selected<%End If%>><%=Server.HTMLEncode(pltArr(2) & "")%></option>
                  </select>
                </span>
              </div>
            </div>
          </div>
          <div class="sr-field">
            <div class="field mb-0">
              <label class="label is-small" for="srTag">标签</label>
              <div class="control">
                <span class="select is-small is-fullwidth">
                  <select id="srTag" name="tagid" title="按标签筛选：类型标签每稿 1 个，专栏标签可多个">
                    <option value=""<%If (qsTag & "") = "" Then%> selected<%End If%>>全部标签</option>
<%
' 标签分组呈现（kind：2=类型标签每稿 1 个、3=专栏标签可多个，其余归「其它」兜底）——
' 与稿件库「挂接标签」下拉同口径；提交/回显仍是标签 id，筛选语义不变
Set rsT = Nothing
tplQ = "SELECT id, name, kind+0 AS kN FROM tags ORDER BY kind, name LIMIT 300"
If g3Ready Then Set rsT = g3.Query(tplQ)
If Not g3Ready Or IsEmpty(rsT) Then Set rsT = conn.Execute(tplQ)
tgKnCur = -1
Do While Not rsT.EOF
    tgKn2 = CLng(rsT("kN") & "")
    If tgKn2 <> tgKnCur Then
        If tgKnCur <> -1 Then Response.Write "</optgroup>"
        If tgKn2 = 2 Then
            Response.Write "<optgroup label=""类型标签（每稿 1 个）"">"
        ElseIf tgKn2 = 3 Then
            Response.Write "<optgroup label=""专栏标签（可多个）"">"
        Else
            Response.Write "<optgroup label=""其它标签"">"
        End If
        tgKnCur = tgKn2
    End If
    optSel = ""
    If (qsTag & "") = CStr(CLng(rsT("id"))) Then optSel = " selected"
    Response.Write "<option value=""" & CLng(rsT("id")) & """" & optSel & ">" & Server.HTMLEncode(rsT("name") & "") & "</option>"
    rsT.MoveNext
Loop
If tgKnCur <> -1 Then Response.Write "</optgroup>"
rsT.Close
Set rsT = Nothing
%>
                  </select>
                </span>
              </div>
            </div>
          </div>
          <div class="sr-field">
            <div class="field mb-0">
              <label class="label is-small" for="srGj">播出时间</label>
              <div class="control">
                <input class="input is-small" id="srGj" type="date" name="gjdata" value="<%=Server.HTMLEncode(qsGj & "")%>" title="按播出日期筛选（与列表「播出时间」列同源）">
              </div>
            </div>
          </div>
          <% ' 提交时间：原「提交时间（单日）」+「提交时间段（区间）」两个控件语义重叠（单日 ⊂ 区间），
             ' 合并为一个区间并允许只填一端——少一个控件、少一条配对校验（起止颠倒由脚本/服务端自动对调） %>
          <div class="sr-field">
            <div class="field mb-0">
              <label class="label is-small" for="docdataks">提交时间（可只填一端）</label>
              <div class="control sr-dates">
                <input class="input is-small" type="date" name="docdataks" id="docdataks" value="<%=Server.HTMLEncode(qsKs & "")%>" title="起始日（含）">
                <span class="has-text-grey">–</span>
                <input class="input is-small" type="date" name="docdatajs" id="docdatajs" value="<%=Server.HTMLEncode(qsJs & "")%>" title="截止日（含）">
              </div>
            </div>
          </div>
          <% ' 动作按钮：与左侧控件同尺寸（is-small，配合容器的 align-items:flex-end → 同一底线），
             ' 不再像原先那样单独一行、只靠 12px 上边距（长标注换行时显得「贴住」上面）；
             ' 两按钮间距由 .sr-actions 的 gap 提供，故不再需要 ml-2（否则双重间距） %>
          <div class="sr-field sr-actions">
            <div class="field mb-0">
              <div class="control">
                <button class="button is-small is-link" type="submit">应用筛选</button>
                <% ' 重置条件＝**清空全部条件并立即出结果**（走「空条件提交＝浏览全部稿件」这一既有语义）。
                   ' 原为 type="reset"：原生重置只把控件恢复成服务端渲染的「当前条件」，不发任何请求
                   ' → 列表不动，用户会以为重置对列表没作用（实测反馈）。
                   ' href 即无脚本回退路径；data-noload 防 js/pageload.js 弹全屏遮罩（该链接被局部刷新接管） %>
                <a class="button is-small" data-noload href="search.asp?ssxs=shi&iPageNum=1">重置条件</a>
              </div>
            </div>
          </div>
          </div>
        </details>
      </div>
    </form>
<% ' —— 外壳终点：以下只余结果区，局部刷新（ajax=1）只回这一段 —— %>
<%End If%>

    <% ' 结果区容器：js/listlive.js 局部刷新时整块替换此节点（表格 + 分页条 / 空态卡）。
       ' data-live-* 即该模块的全部接线（页面与检索条件字段），无 JS 时表单/链接原生可用 %>
    <div id="srResult" data-live-page="search.asp" data-live-form="srForm" data-live-sync="keyword,scope,jzmc,docType,tagid,gjdata,docdataks,docdatajs" data-live-batch-keep="1">
    <%If totalRecords > 0 Then%>
    <% ' 排序条（筛选面板之外、结果区之上：与筛选分层，避免入口繁复） %>
    <%SortBar()%>
    <% ' 呼吸间距已由上方排序条承担（mt-5 + mb-3）：表格与排序条属同一组，不再重复加 24px %>
    <div class="table-container">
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
        <% ' 删除后回跳到「当前这套检索条件 + 当前页码」的结果页（back 由服务端白名单校验）：
           ' 原先 deldoc 一律回稿件库，从检索结果里删除会被弹走、条件丢失。
           ' data-live-del：脚本可用时就地删除（不再离开结果页）；back 是无脚本/失败时的回退目标 %>
        <a class="button is-small is-danger is-light" data-live-del="1" href="deldoc.asp?id=<%=rowId%>&amp;back=<%=Server.URLEncode("search.asp?" & QsCrit() & SortSuffix() & "&iPageNum=" & iPageNum)%>" data-confirm="确定删除该稿件吗？" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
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
        <% ' data-noload：同样由 js/search.js 接管为局部刷新（并把检索表单恢复为空） %>
        <a class="button is-link" data-noload href="search.asp">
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
<% ' —— 尾部（容器闭合 + 页脚脚本 + 预览浮窗）也属外壳，局部刷新一律跳过 —— %>
<%If Not ajaxReq Then%>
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
<% ' 结果区局部刷新（筛选/翻页/即时检索）：与稿件库共用同一实现，接线由 #srResult 的 data-live-* 声明 %>
<script src="js/listlive.js?v=20261029"></script>
<% ' 版本参数必备：否则改了 search.js 浏览器仍吃缓存旧版（原先漏写） %>
<script src="js/search.js?v=20261020"></script>
<% ' 批量模式（多选 → 打包下载 / 批量挂接标签）：与稿件库共用同一脚本 %>
<script src="js/batchdl.js?v=20261029"></script>

</body>
</html>
<%End If%>
<%
' 排序链接目标串：rel（回默认口径）不写 sort/dir，URL 保持干净
Function SortQs(ByVal k, ByVal d)
    If k = "rel" Then
        SortQs = QsCrit()
    Else
        SortQs = QsCrit() & "&sort=" & k & "&dir=" & d
    End If
End Function

' 结果区排序条：与「筛选」分层——筛选在检索面板、排序在结果区上方（不做列头排序：
' ≤768px 表格变卡片列表、表头隐藏，列头排序在移动端不可用）。链接带 data-noload，
' 由 js/listlive.js 接管为局部刷新；href 仍是完整 URL，无脚本可直接点。
Sub SortBar()
    ' mt-5 mb-3：搜索面板是 form 内最后元素、拿不到 Bulma 的底边距，故结果区**首个元素**
    ' 承担 24px 呼吸间距——排序条现在就是首个元素（原挂表格上，被排序条挡住 → 与面板贴住）
    Response.Write "<div class=""level is-mobile mt-5 mb-3""><div class=""level-left""><div class=""level-item""><span class=""is-size-7 has-text-grey mr-1"">排序</span></div><div class=""level-item""><div class=""buttons are-small"">"
    SortItem "rel", "相关度"
    SortItem "id", "记录号"
    SortItem "play", "播出时间"
    SortItem "submit", "提交时间"
    SortItem "reporter", "记者"
    Response.Write "</div></div></div></div>"
End Sub

' 单个排序按钮：当前项高亮并带方向箭头，点击即反向（相关度无方向，恒为默认口径）
Sub SortItem(ByVal k, ByVal lbl)
    Dim cur, nd, cls, arrow
    cur = (sortKey = k) Or (k = "rel" And sortKey = "")
    nd = sortDir
    arrow = ""
    If k <> "rel" And cur Then
        If sortDir = "asc" Then
            nd = "desc"
            arrow = " ↑"
        Else
            nd = "asc"
            arrow = " ↓"
        End If
    End If
    If cur Then
        cls = " is-link"
    Else
        cls = ""
    End If
    Response.Write "<a class=""button is-small" & cls & """ data-noload href=""search.asp?" & SortQs(k, nd) & """"
    If cur Then Response.Write " title=""当前排序，点此反向"""
    Response.Write ">" & lbl & arrow & "</a>"
End Sub

' 分页导航（Bulma level + buttons：首页/上一页/页码跳转/下一页/末页）
Sub ShowNavBar()
    Dim base
    ' 分页链接携带**全部检索条件**（QsCrit 统一 URL 编码、只列非空项）：
    ' 翻页结果因此自足——不再依赖 Session，多标签页/刷新/分享都拿到同一套条件
    ' data-noload：这些链接由 js/search.js 接管为局部刷新（preventDefault 后 fetch），
    ' 导航不会真正发生——没这个标记的话 js/pageload.js 会弹出全屏遮罩且无人关闭
    base = "search.asp?" & QsCrit() & SortSuffix() & "&iPageNum="
    Response.Write "<nav class=""level""><div class=""level-left""><div class=""level-item""><span class=""has-text-grey"">合计 " & totalRecords & " 条</span></div></div>"
    Response.Write "<div class=""level-right""><div class=""buttons"">"
    If iPageNum > 1 Then
        Response.Write "<a class=""button is-small"" data-noload href=""" & base & "1"">首页</a><a class=""button is-small"" data-noload href=""" & base & (iPageNum - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & iPageNum & """ onkeydown=""if(event.keyCode===13){goPage('" & base & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If iPageNum < totalPages Then
        Response.Write "<a class=""button is-small"" data-noload href=""" & base & (iPageNum + 1) & """>下一页</a><a class=""button is-small"" data-noload href=""" & base & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & base & "')"">跳转</button>"
    Response.Write "</div></div></nav>"
End Sub
%>
