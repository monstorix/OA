<%
' rundown_lib.asp — 播出串联单公共库（表结构自适应 + 模板装载 + 表格渲染）
' 宿主页须已包含 conn.asp 与 g3conn.asp（本库依赖 conn/g3、EnsureConn 与
' conn.asp 的 Option Explicit 页面级生效）；日期守卫复用 docplain 的 DateNorm。
'
' 【2.3.24「并发+DDL 丢写」规避】结构初始化为自愈形态：CREATE（ADODB，沿用
' 站点 DDL 策略）→ INFORMATION_SCHEMA 验证 → 验证不通过则【不缓存成功】，
' 下一请求自动重试；页面以 RnReady()=False 渲染就绪提示而非 500。并发首触
' 丢失时后继请求自愈，不产生静默缺表。
' 写路径统一 RnWrite（g3.Exec → GetError()="" 判定 → 失败回退 ADODB 拼接，
' 保留 Err 语义）；读路径统一 RnQ（g3.Query 优先，Empty 回退 conn.Execute，
' 两路 SQL 字面一致）。
' 【引擎规避 2.3.22】全文禁用单行 If...Then...Else 双分支；SQL 短语句分段拼接。

' —— 通用助手（Rn 前缀避免与宿主页/其他 include 重名）——
Function RnValLng(ByVal v)
    Dim t
    t = Trim(v & "")
    RnValLng = 0
    If t = "" Then Exit Function
    If IsNumeric(t) Then
        If CLng(t) >= -2147483648 And CLng(t) <= 2147483647 Then RnValLng = CLng(t)
    End If
End Function

Function RnSqlStr(ByVal s)
    RnSqlStr = Replace(s & "", "'", "''")
End Function

' LIKE 关键字转义：% _ \ 与引号（与站点 SqlLike 同口径）
Function RnSqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    RnSqlLike = t
End Function

Function RnHTM(ByVal s)
    RnHTM = Server.HTMLEncode(s & "")
End Function

' —— 页面资源统一释放（所有出口调用：g3 关闭置位防重复，conn 经 conn.asp
' 的 CloseConn 守卫式释放）——
Sub RnRelease()
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
        g3Ready = False
    End If
    CloseConn
    Set conn = Nothing
End Sub

' —— 读助手：g3 优先、ADODB 回退（两路同一 SQL 字面）；调用方负责 rs.Close ——

Function RnQ(ByVal sql)
    Dim rs
    Set rs = Nothing
    If g3Ready Then
        ' g3.Query 失败静默返回 Empty（Set 赋值不抛错）→ 先重试一次（瞬时故障）
        Set rs = g3.Query(sql)
        If IsEmpty(rs) Then
            Err.Clear
            Set rs = g3.Query(sql)
        End If
    End If
    If IsEmpty(rs) Then
        If adodbMode = "off" Then
            ' 【CONN_MODE off】ADODB 已退役——此支绝不可触 conn（stub 触达即
            ' Err 5 → 响亮 500）。返回空结果集替身，页面按「无数据」降级
            Set rs = New RnNullRs
        Else
            EnsureConn
            Set rs = conn.Execute(sql)
        End If
    End If
    Set RnQ = rs
End Function

' —— off 模式空结果集替身：g3 查询失败时保证调用方 rs.EOF 循环不崩 ——
' （Default Property 带参数是 VBScript 类的要求形态；无参 Default Property
'   在本引擎上有编译风险，禁用）
Class RnNullRs
    Public Property Get EOF
        EOF = True
    End Property
    Public Property Get BOF
        BOF = True
    End Property
    Public Sub MoveNext
    End Sub
    Public Sub Close
    End Sub
    Public Default Property Get Field(ByVal colName)
        Field = Empty
    End Property
End Class

' —— 列保障（探针/补建合并为单函数，规避同族双函数并存触发合并单元编译缺陷）——
' ddlSql 为空 = 仅探针返回是否存在；非空 = 探针 → ALTER（g3 主路）→ **复验**。
' 【教训】ALTER 后必须复验：g3.Exec 失败静默，不复验会把「未补建成功」误判
' 为就绪并缓存，随后新列 SELECT 报错引发整页故障（off 模式下即整页 500）。
Function RnColOk(ByVal tbl, ByVal colName, ByVal ddlSql)
    Dim rs, found
    RnColOk = False
    On Error Resume Next
    Err.Clear
    Set rs = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & RnSqlStr(tbl) & "' AND COLUMN_NAME='" & RnSqlStr(colName) & "'")
    found = False
    If Err.Number = 0 Then
        If Not rs.EOF Then
            If CLng(rs("cnt") & "") > 0 Then found = True
        End If
        rs.Close
        Set rs = Nothing
    End If
    Err.Clear
    If found Then
        RnColOk = True
        On Error GoTo 0
        Exit Function
    End If
    If ddlSql = "" Then
        On Error GoTo 0
        Exit Function
    End If
    If g3Ready Then
        g3.Exec ddlSql
        Err.Clear
    End If
    If adodbMode <> "off" Then
        EnsureConn
        conn.Execute ddlSql
        Err.Clear
    End If
    ' 复验
    Set rs = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & RnSqlStr(tbl) & "' AND COLUMN_NAME='" & RnSqlStr(colName) & "'")
    If Err.Number = 0 Then
        If Not rs.EOF Then
            If CLng(rs("cnt") & "") > 0 Then RnColOk = True
        End If
        rs.Close
        Set rs = Nothing
    End If
    Err.Clear
    On Error GoTo 0
End Function

' —— 写助手：Exec 成功以 GetError()="" 判定（g3.Exec 失败静默，探针实证）；
' 未确认（g3 未就绪 / 失败）回退 ADODB。ADODB 兜底自包含（OERN 内以 Err
' 判定返回值）：CONN_MODE off 下 stub 的 Err 5 在本函数内吸收，调用方按
' Boolean 返回值感知成败，绝不向调用方抛 500 ——
Function RnWrite(ByVal sql)
    RnWrite = False
    If g3Ready Then
        On Error Resume Next
        Err.Clear
        g3.Exec sql
        If Err.Number = 0 Then
            If g3.GetError() = "" Then RnWrite = True
        End If
        Err.Clear
        On Error GoTo 0
        If RnWrite Then Exit Function
    End If
    ' off 模式跳过 ADODB 兜底（stub 必抛 Err 5，仅制造日志噪声，无实际收益）
    If adodbMode = "off" Then Exit Function
    EnsureConn
    On Error Resume Next
    Err.Clear
    conn.Execute sql
    If Err.Number = 0 Then RnWrite = True
    Err.Clear
    On Error GoTo 0
End Function

' —— 表结构自适应（Session 缓存成功；失败不缓存 → 下次请求重试）——
' 结构版本号：新增列/表时递增，会话内即使已缓存就绪也会重跑一次自适应
' 补建（幂等），避免「老会话永不升级结构」——否则新代码 SELECT 新列会报错
Const RN_SCHEMA_V = 5
Function RnReady()
    ' 未就绪（首访 / 上次失败被显式置 False / 版本落后）→ 重跑自适应补建；
    ' 补建幂等，失败不缓存就绪 → 下一请求自动重试
    If Not Session("RundownReady") Then
        RnEnsureTables
    ElseIf CLng("0" & (Session("RundownSchemaV") & "")) < RN_SCHEMA_V Then
        RnEnsureTables
    End If
    RnReady = Session("RundownReady")
End Function

Sub RnEnsureTables()
    ' 【CONN_MODE off 修订】DDL 主路 = g3.Exec（B1a 探针实证可用；失败静默 →
    ' GetError 判定 + INFORMATION_SCHEMA 验证双保险）——off 模式下 conn 为
    ' 响亮失败 stub，ADODB 不可能落地任何语句。ADODB 仅作 eager/lazy 模式下
    ' g3 不可用时的兜底。失败不缓存 → 下一请求自动重试（CREATE IF NOT EXISTS
    ' 幂等，部分成功可补齐；2.3.24 并发 DDL 丢写为响亮报错，重试即自愈）。
    Dim okAll, rsC, cntTpl, ddl1, ddl2, ddl3, ddl4, ddl5
    okAll = False
    ' 本轮未通过前一律不就绪（显式置 False 覆盖旧会话的 True 残留——教训：
    ' 版本重跑失败而残留 True 会让页面继续 SELECT 尚不存在的新列 → 整页故障）
    Session("RundownReady") = False
    Session("RundownSchemaV") = ""
    Session("RundownErr") = ""
    ddl1 = "CREATE TABLE IF NOT EXISTS rundown (id int NOT NULL AUTO_INCREMENT, rdate date NOT NULL, title varchar(100) NOT NULL DEFAULT '', tpl_id int NOT NULL DEFAULT 0, status tinyint NOT NULL DEFAULT 0, creator_id int NOT NULL DEFAULT 0, creator_name varchar(20) NOT NULL DEFAULT '', create_time datetime NOT NULL, mod_time datetime NULL, remark varchar(255) NOT NULL DEFAULT '', colname varchar(50) NOT NULL DEFAULT '', PRIMARY KEY (id), KEY idx_rundown_date (rdate)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ddl2 = "CREATE TABLE IF NOT EXISTS rundown_item (id int NOT NULL AUTO_INCREMENT, rundown_id int NOT NULL, sortno int NOT NULL DEFAULT 0, item_type tinyint NOT NULL DEFAULT 1, doc_id int NULL, colname varchar(50) NOT NULL DEFAULT '', title varchar(200) NOT NULL DEFAULT '', reporter varchar(100) NOT NULL DEFAULT '', duration varchar(20) NOT NULL DEFAULT '', source varchar(100) NOT NULL DEFAULT '', remark varchar(255) NOT NULL DEFAULT '', PRIMARY KEY (id), KEY idx_ri_rundown (rundown_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ddl3 = "CREATE TABLE IF NOT EXISTS rundown_tpl (id int NOT NULL AUTO_INCREMENT, name varchar(50) NOT NULL, scope tinyint NOT NULL DEFAULT 0, cols varchar(255) NOT NULL DEFAULT 'seq,colname,title,reporter,duration,source,remark', headtext varchar(100) NOT NULL DEFAULT '', signline varchar(255) NOT NULL DEFAULT '制作,审核', signstyle tinyint NOT NULL DEFAULT 0, paper tinyint NOT NULL DEFAULT 0, defcol varchar(50) NOT NULL DEFAULT '', titleprefix varchar(60) NOT NULL DEFAULT '{type}{col}', headprefix tinyint NOT NULL DEFAULT 0, txthead varchar(200) NOT NULL DEFAULT '', txtitem varchar(120) NOT NULL DEFAULT '', remark varchar(255) NOT NULL DEFAULT '', PRIMARY KEY (id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ddl4 = "CREATE TABLE IF NOT EXISTS rundown_col (id int NOT NULL AUTO_INCREMENT, name varchar(50) NOT NULL, sortno int NOT NULL DEFAULT 0, PRIMARY KEY (id), UNIQUE KEY uk_rn_col (name)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ' 审播单（单篇稿件表单）模板：rowdef 为行定义文本（见 RnRenderDocForm 注释）；
    ' paper 0=横向 A4（左右两栏，竖切为 A5）/ 1=纵向 A4（上下两篇，横切为 A5）
    ddl5 = "CREATE TABLE IF NOT EXISTS docform_tpl (id int NOT NULL AUTO_INCREMENT, name varchar(50) NOT NULL, headtext varchar(100) NOT NULL DEFAULT '审播单', rowdef mediumtext NOT NULL, paper tinyint NOT NULL DEFAULT 0, headprefix tinyint NOT NULL DEFAULT 0, remark varchar(255) NOT NULL DEFAULT '', titleprefix varchar(60) NOT NULL DEFAULT '{type}{col}', PRIMARY KEY (id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    On Error Resume Next
    ' —— 执行 DDL：g3 主路（off 模式唯一常态路径）；ADODB 仅 eager/lazy
    '    且 g3 不可用时兜底。CREATE IF NOT EXISTS 幂等，四句一气执行——
    '    **不依赖 GetError 串联**（残留错误态会误跳过后续语句），
    '    最终以 INFORMATION_SCHEMA 验证为唯一裁决 ——
    If g3Ready Then
        Err.Clear
        g3.Exec ddl1
        g3.Exec ddl2
        g3.Exec ddl3
        g3.Exec ddl4
        g3.Exec ddl5
        Err.Clear
    ElseIf adodbMode <> "off" Then
        Err.Clear
        EnsureConn
        conn.Execute ddl1
        conn.Execute ddl2
        conn.Execute ddl3
        conn.Execute ddl4
        conn.Execute ddl5
        Err.Clear
    End If
    ' —— 验证：五表齐备才算就绪（部分成功不缓存，重试补齐）——
    Err.Clear
    Set rsC = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ('rundown','rundown_item','rundown_tpl','rundown_col','docform_tpl')")
    If Err.Number = 0 Then
        If Not rsC.EOF Then
            If CLng(rsC("cnt") & "") = 5 Then okAll = True
        End If
        rsC.Close
        Set rsC = Nothing
    End If
    Err.Clear
    If Not okAll Then Session("RundownErr") = "数据表创建或校验未通过（可刷新重试）"
    ' —— signstyle / paper 列自适应补建：探针 → ALTER → **复验**，
    '    复验未通过即判定结构不就绪（绝不让页面带着缺列进入查询）——
    If okAll Then
        If Not RnColOk("rundown_tpl", "signstyle", "ALTER TABLE rundown_tpl ADD COLUMN signstyle tinyint NOT NULL DEFAULT 0") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.signstyle 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "paper", "ALTER TABLE rundown_tpl ADD COLUMN paper tinyint NOT NULL DEFAULT 0") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.paper 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown", "colname", "ALTER TABLE rundown ADD COLUMN colname varchar(50) NOT NULL DEFAULT ''") Then
            okAll = False
            Session("RundownErr") = "列 rundown.colname 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "defcol", "ALTER TABLE rundown_tpl ADD COLUMN defcol varchar(50) NOT NULL DEFAULT ''") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.defcol 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "titleprefix", "ALTER TABLE rundown_tpl ADD COLUMN titleprefix varchar(60) NOT NULL DEFAULT '{type}{col}'") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.titleprefix 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "headprefix", "ALTER TABLE rundown_tpl ADD COLUMN headprefix tinyint NOT NULL DEFAULT 0") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.headprefix 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "txthead", "ALTER TABLE rundown_tpl ADD COLUMN txthead varchar(200) NOT NULL DEFAULT ''") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.txthead 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("rundown_tpl", "txtitem", "ALTER TABLE rundown_tpl ADD COLUMN txtitem varchar(120) NOT NULL DEFAULT ''") Then
            okAll = False
            Session("RundownErr") = "列 rundown_tpl.txtitem 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("docform_tpl", "paper", "ALTER TABLE docform_tpl ADD COLUMN paper tinyint NOT NULL DEFAULT 0") Then
            okAll = False
            Session("RundownErr") = "列 docform_tpl.paper 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("docform_tpl", "titleprefix", "ALTER TABLE docform_tpl ADD COLUMN titleprefix varchar(60) NOT NULL DEFAULT '{type}{col}'") Then
            okAll = False
            Session("RundownErr") = "列 docform_tpl.titleprefix 补建失败"
        End If
    End If
    If okAll Then
        If Not RnColOk("docform_tpl", "headprefix", "ALTER TABLE docform_tpl ADD COLUMN headprefix tinyint NOT NULL DEFAULT 0") Then
            okAll = False
            Session("RundownErr") = "列 docform_tpl.headprefix 补建失败"
        End If
    End If
    ' —— 结构体检：四表期望列齐备才算就绪（兜底「ALTER 未落地」与历史建表缺列；
    '    逐表一条 IN 计数查询，代价可忽略）——
    Dim shpTbls, shpCols, shpNeed, shpi, shpRs, shpShort
    shpTbls = Array("rundown", "rundown_item", "rundown_tpl", "rundown_col", "docform_tpl")
    shpCols = Array("'id','rdate','title','tpl_id','status','creator_id','creator_name','create_time','mod_time','remark','colname'", "'id','rundown_id','sortno','item_type','doc_id','colname','title','reporter','duration','source','remark'", "'id','name','scope','cols','headtext','signline','remark','signstyle','paper','defcol','titleprefix','headprefix','txthead','txtitem'", "'id','name','sortno'", "'id','name','headtext','rowdef','paper','remark','titleprefix','headprefix'")
    shpNeed = Array(11, 11, 14, 3, 8)
    If okAll Then
        For shpi = 0 To 4
            shpShort = True
            Err.Clear
            Set shpRs = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & shpTbls(shpi) & "' AND COLUMN_NAME IN (" & shpCols(shpi) & ")")
            If Err.Number = 0 Then
                If Not shpRs.EOF Then
                    If CLng(shpRs("cnt") & "") >= shpNeed(shpi) Then shpShort = False
                End If
                shpRs.Close
                Set shpRs = Nothing
            End If
            Err.Clear
            If shpShort Then
                okAll = False
                Session("RundownErr") = "表 " & shpTbls(shpi) & " 列结构不完整（补建未落地，请刷新重试）"
            End If
        Next
    End If
    ' —— 首次就绪播种两套默认模板（尽力而为；失败不影响就绪判定，可手工补建）——
    If okAll Then
        Err.Clear
        Set rsC = RnQ("SELECT COUNT(*) AS cnt FROM rundown_tpl")
        If Err.Number = 0 Then
            cntTpl = CLng(rsC("cnt") & "")
            rsC.Close
            Set rsC = Nothing
            If cntTpl = 0 Then
                RnWrite "INSERT INTO rundown_tpl (name, scope, cols, headtext, signline, remark) VALUES ('电视播出串联单', 1, 'seq,colname,title,reporter,duration,remark', '{sitename} 播出串联单', '制作,审核', '电视栏目日常播出核对（手签）')"
                RnWrite "INSERT INTO rundown_tpl (name, scope, cols, headtext, signline, remark) VALUES ('新媒体发布清单', 2, 'seq,colname,title,reporter,source,remark', '{sitename} 新媒体发布清单', '编辑,审核', '新媒体平台登载内容核对（手签）')"
            End If
        End If
        Err.Clear
    End If
    ' —— 审播单默认模板播种（首行标题 / 来源·播出时间 / 初审·复审·终审 / 播音·备注）——
    If okAll Then
        Err.Clear
        Set rsC = RnQ("SELECT COUNT(*) AS cnt FROM docform_tpl")
        If Err.Number = 0 Then
            cntTpl = CLng(rsC("cnt") & "")
            rsC.Close
            Set rsC = Nothing
            If cntTpl = 0 Then
                Dim selSeed
                selSeed = "稿件标题|title" & vbLf
                selSeed = selSeed & "来源（记者）|reporter;播出时间|gjdata" & vbLf
                selSeed = selSeed & "初审人|blank" & vbLf
                selSeed = selSeed & "复审人|blank" & vbLf
                selSeed = selSeed & "终审人|blank" & vbLf
                selSeed = selSeed & "播音|blank;备注|blank"
                RnWrite "INSERT INTO docform_tpl (name, headtext, rowdef, remark) VALUES ('审播单（默认）', '{sitename} 审播单', '" & RnSqlStr(selSeed) & "', '单篇稿件审播签单')"
            End If
        End If
        Err.Clear
    End If
    On Error GoTo 0
    ' 仅成功时缓存；失败留空 → 下一请求自动重试（2.3.24 并发 DDL 丢写自愈）
    If okAll Then
        Session("RundownReady") = True
        Session("RundownSchemaV") = RN_SCHEMA_V
    End If
End Sub

' —— 模板装载 ——
' 返回 Array(id, name, scope, cols, headtext, signline, remark)；不存在返回 Empty
Function RnTplById(ByVal tid)
    Dim rs, tidL
    tidL = RnValLng(tid)
    If tidL <= 0 Then Exit Function
    Set rs = RnQ("SELECT id, name, scope+0 AS scopeNum, cols, headtext, signline, remark, signstyle+0 AS signstyleNum, paper+0 AS paperNum, defcol, titleprefix, headprefix+0 AS hpNum, txthead, txtitem FROM rundown_tpl WHERE id=" & tidL)
    If rs.EOF Then
        rs.Close
        Set rs = Nothing
        Exit Function
    End If
    ' 数组形态：0=id 1=name 2=scope 3=cols 4=headtext 5=signline 6=remark
    '           7=signstyle(0 横线/1 表格) 8=paper(0 横向/1 纵向) 9=defcol(默认栏目)
    '           10=titleprefix(标题前缀令牌：{platform}{type}{col})
    '           11=headprefix(表头 {title} 是否带前缀：1=带，0=仅原单标题)
    '           12=txthead(纯文本导出开头格式) 13=txtitem(纯文本条目行格式)
    RnTplById = Array(CLng(rs("id") & ""), rs("name") & "", CLng(rs("scopeNum") & ""), rs("cols") & "", rs("headtext") & "", rs("signline") & "", rs("remark") & "", CLng(rs("signstyleNum") & ""), CLng(rs("paperNum") & ""), rs("defcol") & "", rs("titleprefix") & "", CLng(rs("hpNum") & ""), rs("txthead") & "", rs("txtitem") & "")
    rs.Close
    Set rs = Nothing
End Function

' 栏目适用范围文案：0 通用 / 1 标准稿件 / 2 新媒
Function RnScopeName(ByVal sc)
    Select Case CLng(sc)
        Case 1
            RnScopeName = "标准稿件"
        Case 2
            RnScopeName = "新媒体"
        Case Else
            RnScopeName = "通用"
    End Select
End Function

' 表格列键 → 列名（白名单键集固定，模板仅可挑选与排序，不可注入列名）
Function RnColLabel(ByVal k)
    Select Case k
        Case "seq"      : RnColLabel = "序号"
        Case "colname"  : RnColLabel = "栏目"
        Case "title"    : RnColLabel = "标题"
        Case "reporter" : RnColLabel = "记者/编辑"
        Case "duration" : RnColLabel = "时长"
        Case "source"   : RnColLabel = "来源"
        Case "remark"   : RnColLabel = "备注"
        Case Else       : RnColLabel = ""
    End Select
End Function

' 模板是否启用了某列键（cols 白名单判定；用于「列未启用则相关汇总/装饰一并隐藏」，
' 例如未启用 duration 时打印页不显示总时长）
Function RnColOn(ByVal tplArr, ByVal colKey)
    Dim cols, i
    cols = Split(tplArr(3) & "", ",")
    For i = 0 To UBound(cols)
        If LCase(Trim(cols(i))) = LCase(Trim(colKey & "")) Then
            RnColOn = True
            Exit Function
        End If
    Next
    RnColOn = False
End Function

' 表头标题占位替换：{sitename} {date} {title}
Function RnHeadText(ByVal headTpl, ByVal siteName, ByVal rdDate, ByVal rdTitle)
    Dim h
    h = headTpl & ""
    If Trim(h) = "" Then h = "{sitename} 播出串联单"
    h = Replace(h, "{sitename}", siteName)
    h = Replace(h, "{date}", rdDate)
    h = Replace(h, "{title}", rdTitle)
    RnHeadText = h
End Function

' —— 串联单表格渲染（打印页与导出端点共用，输出纯 HTML 片段）——
' tplArr：RnTplById 返回形态；itemsArr：每元素 Array(id, sortno, item_type,
' doc_id, colname, title, reporter, duration, source, remark)；blankRows：
' 追加空白手填行数（线下打印补记用）
Function RnRenderTable(ByVal tplArr, ByVal rdDate, ByVal rdTitle, ByRef itemsArr, ByVal itemCount, ByVal blankRows)
    Dim h, cols, k, i, it, n, sigs, sig, nDisp, nameSpan, hasSig
    h = ""
    cols = Split(tplArr(3) & "", ",")
    ' 有效列数（模板可能含非法键 → 表头与数据行一致跳过，据此计算签名行跨列）
    nDisp = 0
    For i = 0 To UBound(cols)
        If RnColLabel(Trim(cols(i))) <> "" Then nDisp = nDisp + 1
    Next
    h = h & "<table class=""rd-table""><thead><tr>"
    For i = 0 To UBound(cols)
        k = Trim(cols(i))
        If RnColLabel(k) <> "" Then
            h = h & "<th>" & RnColLabel(k) & "</th>"
        End If
    Next
    h = h & "</tr></thead><tbody>"
    For i = 0 To itemCount - 1
        it = itemsArr(i)
        ' rd-it-tr：条目行标记（打印页快速编辑据此定位；空白/签名/空态行不带，
        ' class 无样式定义，对打印与 doc 导出零影响）
        h = h & "<tr class=""rd-it-tr"">"
        For n = 0 To UBound(cols)
            k = Trim(cols(n))
            Select Case k
                Case "seq"
                    h = h & "<td class=""rd-c-seq"">" & (i + 1) & "</td>"
                Case "colname"
                    h = h & "<td>" & RnHTM(it(4)) & "</td>"
                Case "title"
                    h = h & "<td class=""rd-c-title"">" & RnHTM(it(5)) & "</td>"
                Case "reporter"
                    h = h & "<td>" & RnHTM(it(6)) & "</td>"
                Case "duration"
                    h = h & "<td>" & RnHTM(it(7)) & "</td>"
                Case "source"
                    h = h & "<td>" & RnHTM(it(8)) & "</td>"
                Case "remark"
                    h = h & "<td>" & RnHTM(it(9)) & "</td>"
            End Select
        Next
        h = h & "</tr>"
    Next
    For i = 1 To blankRows
        h = h & "<tr>"
        For n = 0 To UBound(cols)
            k = Trim(cols(n))
            If k <> "" And RnColLabel(k) <> "" Then
                If k = "seq" Then
                    h = h & "<td class=""rd-c-seq"">" & (itemCount + i) & "</td>"
                Else
                    h = h & "<td>&nbsp;</td>"
                End If
            End If
        Next
        h = h & "</tr>"
    Next
    If itemCount = 0 And blankRows = 0 Then
        h = h & "<tr><td colspan=""" & nDisp & """ class=""rd-empty"">本单暂无条目</td></tr>"
    End If
    ' 签名区双形态：signstyle 0=下划线手签行（表格下方） 1=签名行并入同一表格
    ' （同一大框内，每个签名人占一行：签名 | 签字 | 日期）
    sigs = Split(tplArr(5) & "", ",")
    hasSig = False
    For i = 0 To UBound(sigs)
        If Trim(sigs(i)) <> "" Then hasSig = True
    Next
    If RnValLng(tplArr(7)) = 1 Then
        If hasSig Then
            If nDisp >= 3 Then
                nameSpan = nDisp - 2
                For i = 0 To UBound(sigs)
                    sig = Trim(sigs(i))
                    If sig <> "" Then
                        h = h & "<tr class=""rd-sign-tr""><td colspan=""" & nameSpan & """ class=""rd-sign-name"">" & RnHTM(sig) & "</td><td class=""rd-sign-box"">签字</td><td class=""rd-sign-box"">日期</td></tr>"
                    End If
                Next
            ElseIf nDisp > 0 Then
                ' 列数不足三列：签名信息收缩为整行（保底可手签）
                For i = 0 To UBound(sigs)
                    sig = Trim(sigs(i))
                    If sig <> "" Then
                        h = h & "<tr class=""rd-sign-tr""><td colspan=""" & nDisp & """ class=""rd-sign-name"">" & RnHTM(sig) & "　签字：＿＿＿＿＿　日期：＿＿＿＿＿</td></tr>"
                    End If
                Next
            End If
        End If
        h = h & "</tbody></table>"
    Else
        h = h & "</tbody></table>"
        h = h & "<div class=""rd-sign"">"
        For i = 0 To UBound(sigs)
            sig = Trim(sigs(i))
            If sig <> "" Then
                h = h & "<span class=""rd-sign-item"">" & RnHTM(sig) & "：<span class=""rd-sign-line""></span></span>"
            End If
        Next
        h = h & "</div>"
    End If
    RnRenderTable = h
End Function

' —— 栏目字典（固定存储，编排页 datalist 建议 + 保存时自动登记）——
' 返回逗号连接的栏目名 CSV（空表返回空串）
Function RnColNamesCsv()
    Dim rs, out, nm
    out = ""
    Set rs = RnQ("SELECT name FROM rundown_col ORDER BY sortno, id LIMIT 50")
    Do While Not rs.EOF
        nm = rs("name") & ""
        If nm <> "" Then
            If out <> "" Then out = out & ","
            out = out & nm
        End If
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
    RnColNamesCsv = out
End Function

' —— 审播单（单篇稿件表单）模板与渲染 ——
' rowdef 语法：每行一个表格行；行内一个或多个「标签|取值键」对，用 ; 分隔。
' 取值键白名单：title（标题）/reporter（记者）/gjdata（播出时间）/doctype（类型）
'              /tags（标签）/status（审稿状态）/docid（记录号）/content（稿件正文）
'              /blank（空白手签栏）；未识别的键按空白处理。
Function RnFormKeysCsv()
    RnFormKeysCsv = "title,reporter,gjdata,doctype,tags,status,docid,content,blank"
End Function

' —— 标签三分类读取（tags.kind：1 平台 / 2 类型 / 3 专栏）——
' kind 列就绪探测（只读、成功才缓存；补建由「标签管理」页或含 docplain 的页面负责）
Function RnTagKindReady()
    Dim rsK, okK
    If IsEmpty(Session("RnTagKindOk")) Then
        okK = False
        On Error Resume Next
        Err.Clear
        Set rsK = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                      " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='tags' AND COLUMN_NAME='kind'")
        If Not IsEmpty(rsK) Then
            If Not rsK.EOF Then okK = (RnValLng(rsK("cnt") & "") > 0)
            rsK.Close
            Set rsK = Nothing
        End If
        Err.Clear
        On Error GoTo 0
        If okK Then Session("RnTagKindOk") = True
    End If
    RnTagKindReady = (Session("RnTagKindOk") = True)
End Function

' 稿件标签读取：typeName=类型标签名（首个 kind=2）；colCsv=专栏标签名（kind=3，顿号连接）
' 平台标签（kind=1）不由绑定表承载，此处忽略；分类列未就绪时全部按专栏处理。
' 查询失败静默（前缀功能降级为不加前缀，不影响拣稿）
Sub RnDocTags(ByVal docId, ByRef typeName, ByRef colCsv)
    Dim rsT, kn, v
    typeName = ""
    colCsv = ""
    If RnValLng(docId) <= 0 Then Exit Sub
    On Error Resume Next
    Err.Clear
    Set rsT = Nothing
    If RnTagKindReady() Then
        Set rsT = RnQ("SELECT t.name, t.kind+0 AS kN FROM doc_tags dt INNER JOIN tags t ON t.id=dt.tags_id" & _
                      " WHERE dt.doc_id=" & RnValLng(docId) & " ORDER BY t.kind, t.id")
    Else
        Set rsT = RnQ("SELECT t.name FROM doc_tags dt INNER JOIN tags t ON t.id=dt.tags_id" & _
                      " WHERE dt.doc_id=" & RnValLng(docId) & " ORDER BY t.id")
    End If
    If Err.Number = 0 Then
        If Not IsEmpty(rsT) Then
            Do While Not rsT.EOF
                v = rsT("name") & ""
                kn = 3
                If RnTagKindReady() Then kn = RnValLng(rsT("kN") & "")
                If kn = 2 Then
                    If typeName = "" Then typeName = v
                ElseIf kn <> 1 Then
                    If colCsv <> "" Then colCsv = colCsv & "、"
                    colCsv = colCsv & v
                End If
                rsT.MoveNext
            Loop
            rsT.Close
            Set rsT = Nothing
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Sub

' 平台标签显示名（site_settings 可改名；未就绪/无值回退 标准 / 新媒）
Function RnPlatName(ByVal typeVal)
    Dim rsP, key, nm, okP
    nm = ""
    key = "tag_platform_0_name"
    If RnValLng(typeVal) = 1 Then key = "tag_platform_1_name"
    okP = (Session("RnSetOk") = True)
    On Error Resume Next
    Err.Clear
    If Not okP Then
        Set rsP = RnQ("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
                      " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='site_settings'")
        If Not IsEmpty(rsP) Then
            If Not rsP.EOF Then okP = (RnValLng(rsP("cnt") & "") > 0)
            rsP.Close
            Set rsP = Nothing
        End If
        If okP Then Session("RnSetOk") = True
    End If
    If okP Then
        Set rsP = RnQ("SELECT setting_value FROM site_settings WHERE setting_key='" & key & "'")
        If Not IsEmpty(rsP) Then
            If Not rsP.EOF Then nm = Trim(rsP("setting_value") & "")
            rsP.Close
            Set rsP = Nothing
        End If
    End If
    Err.Clear
    On Error GoTo 0
    If nm = "" Then
        nm = "标准"
        If RnValLng(typeVal) = 1 Then nm = "新媒"
    End If
    RnPlatName = nm
End Function

' 标题前缀合成（核心：给定令牌模式串）：
'   {platform} → 【平台显示名】  {type} → 【类型标签】  {col} → 每个专栏标签各一括号【专栏】
'   其余字符原样保留；空项不留空括号；整串为空（模式留空或各令牌皆空）则返回空串＝不加前缀
Function RnPrefixByPat(ByVal pat, ByVal platName, ByVal typeName, ByVal colCsv)
    Dim colArr, colStr, ci
    pat = pat & ""
    If Trim(pat) = "" Then Exit Function
    If platName <> "" Then
        pat = Replace(pat, "{platform}", "【" & platName & "】")
    Else
        pat = Replace(pat, "{platform}", "")
    End If
    If typeName <> "" Then
        pat = Replace(pat, "{type}", "【" & typeName & "】")
    Else
        pat = Replace(pat, "{type}", "")
    End If
    colStr = ""
    If colCsv <> "" Then
        colArr = Split(colCsv, "、")
        For ci = 0 To UBound(colArr)
            If Trim(colArr(ci)) <> "" Then colStr = colStr & "【" & Trim(colArr(ci)) & "】"
        Next
    End If
    pat = Replace(pat, "{col}", colStr)
    RnPrefixByPat = pat
End Function

' 串联单模板前缀（rundown_tpl.titleprefix 位于 tplArr(10)）；旧形态数组安全返回空
Function RnTitlePrefix(ByVal tplArr, ByVal platName, ByVal typeName, ByVal colCsv)
    If Not IsArray(tplArr) Then Exit Function
    If UBound(tplArr) < 10 Then Exit Function
    RnTitlePrefix = RnPrefixByPat(tplArr(10), platName, typeName, colCsv)
End Function

' 取值单元格：返回可直接输出的 HTML（文本类均经 HTMLEncode，content 为正文 HTML 原样）
Function RnFormVal(ByVal key, ByVal doc)
    Dim k
    k = LCase(Trim(key & ""))
    Select Case k
        Case "title"    : RnFormVal = RnHTM(doc("title"))
        Case "reporter" : RnFormVal = RnHTM(doc("reporter"))
        Case "gjdata"   : RnFormVal = RnHTM(doc("gjdata"))
        Case "doctype"  : RnFormVal = RnHTM(doc("doctype"))
        Case "tags"     : RnFormVal = RnHTM(doc("tags"))
        Case "status"   : RnFormVal = RnHTM(doc("status"))
        Case "docid"    : RnFormVal = "#" & RnHTM(doc("docid"))
        Case "content"  : RnFormVal = doc("content") & ""
        Case Else       : RnFormVal = "&nbsp;"
    End Select
End Function

' 逐稿取数并生成审播单行块（导出端点与打印视图共用；forms 由调用方 ReDim(99)）：
' idArr=稿件 id 数组，idCount=数量；tplArr=RnFormTplById 形态；outCount 出参为实际生成数
Sub RnDocformForms(ByRef idArr, ByVal idCount, ByVal tplArr, ByVal siteName, ByRef forms, ByRef outCount)
    Dim k, curId, wantContent, strSql, rsL, rsT, tagRs, tagBuf, doc, cellHead, paperV, docHeadTitle
    Dim docTitle, docRep, docGj, docTypeV, docStatusV, docContent
    Dim docTypeNum, docTitleShow, pfTypeTag, pfColTags
    Dim platN0, platN1
    Dim repUidV, tagIdsBuf, docRepMain, repSubIds
    ' 平台显示名每批只查一次（site_settings 主键读），循环内按下标取用——
    ' 避免批量导出/打印时逐稿重复查询（N+1）
    platN0 = RnPlatName(0)
    platN1 = RnPlatName(1)
    wantContent = (InStr(LCase(tplArr(3) & ""), "content") > 0)
    paperV = RnValLng(tplArr(5))
    If paperV <> 1 Then paperV = 0
    outCount = 0
    For k = 0 To idCount - 1
        curId = CLng(idArr(k))
        ' 正文仅在模板确实引用 content 时读取（避免无谓搬大字段）
        If wantContent Then
            strSql = "SELECT d.DocTitle, d.Reporter, u.username AS rname, DATE_FORMAT(d.gjdata, '%Y-%m-%d') AS gjS, d.type+0 AS typeNum, d.status+0 AS statusNum, d.DocContent"
        Else
            strSql = "SELECT d.DocTitle, d.Reporter, u.username AS rname, DATE_FORMAT(d.gjdata, '%Y-%m-%d') AS gjS, d.type+0 AS typeNum, d.status+0 AS statusNum"
        End If
        strSql = strSql & " FROM doc d LEFT JOIN oauser u ON u.id = d.Reporter WHERE d.id=" & curId
        Set rsL = RnQ(strSql)
        If Not rsL.EOF Then
            docTitle = rsL("DocTitle") & ""
            docRep = rsL("rname") & ""
            docRepMain = docRep
            repUidV = rsL("Reporter") & ""
            docGj = rsL("gjS") & ""
            docTypeNum = CLng(rsL("typeNum") & "")
            If docTypeNum = 1 Then
                docTypeV = "新媒体稿件"
            Else
                docTypeV = "标准稿件"
            End If
            If CLng(rsL("statusNum") & "") = 1 Then
                docStatusV = "已通过"
            ElseIf CLng(rsL("statusNum") & "") = 2 Then
                docStatusV = "未通过"
            Else
                docStatusV = "未审"
            End If
            If wantContent Then
                docContent = rsL("DocContent") & ""
            Else
                docContent = ""
            End If
            rsL.Close
            Set rsL = Nothing
            ' 合作记者：一稿多记时追加绑定表中除主记者外的其余记者（顿号连接）；
            ' 绑定表未就绪（ScoreReady=False）时退化为仅主记者，与稿件库列表同口径。
            ' repSubIds 同步收集合作记者 user_id CSV（打印页记者面板回显用）
            repSubIds = ""
            If ScoreReady() Then
                Set rsT = RnQ("SELECT dr.user_id, u.username AS rname FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id INNER JOIN doc d ON d.id = dr.doc_id WHERE dr.doc_id=" & curId & " AND (d.Reporter IS NULL OR dr.user_id <> d.Reporter) ORDER BY dr.user_id")
                Do While Not rsT.EOF
                    If docRep <> "" Then docRep = docRep & "、"
                    docRep = docRep & (rsT("rname") & "")
                    If repSubIds <> "" Then repSubIds = repSubIds & ","
                    repSubIds = repSubIds & CLng(rsT("user_id") & "")
                    rsT.MoveNext
                Loop
                rsT.Close
                Set rsT = Nothing
            End If
            ' 标签（顿号连接；分类就绪时类型在前、专栏在后）；tagIdsBuf 同步收集
            ' 标签 id CSV（就地编辑面板回显用，与显示串同序）
            tagBuf = ""
            tagIdsBuf = ""
            Set tagRs = Nothing
            If RnTagKindReady() Then
                Set tagRs = RnQ("SELECT t.id, t.name FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id=" & curId & " ORDER BY t.kind, t.id")
            Else
                Set tagRs = RnQ("SELECT t.id, t.name FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id WHERE dt.doc_id=" & curId & " ORDER BY t.id")
            End If
            Do While Not tagRs.EOF
                If tagBuf <> "" Then tagBuf = tagBuf & "、"
                tagBuf = tagBuf & (tagRs("name") & "")
                If tagIdsBuf <> "" Then tagIdsBuf = tagIdsBuf & ","
                tagIdsBuf = tagIdsBuf & CLng(tagRs("id") & "")
                tagRs.MoveNext
            Loop
            tagRs.Close
            Set tagRs = Nothing
            ' 标题前缀（本审播单模板 titleprefix 令牌，与串联单同款机制）：
            ' 只作用于「稿件标题」取值单元格；单据表头（cellHead 的 {title}）保持原稿标题
            docTitleShow = docTitle
            If UBound(tplArr) >= 6 Then
                RnDocTags curId, pfTypeTag, pfColTags
                If docTypeNum = 1 Then
                    docTitleShow = RnPrefixByPat(tplArr(6), platN1, pfTypeTag, pfColTags) & docTitle
                Else
                    docTitleShow = RnPrefixByPat(tplArr(6), platN0, pfTypeTag, pfColTags) & docTitle
                End If
            End If
            Set doc = Crt("Scripting.Dictionary")
            doc("title") = docTitleShow
            ' titleRaw = 不带前缀的原稿标题：打印页快速编辑的输入初值/回写口径
            ' （编辑保存的是 doc.DocTitle 本体，前缀属模板渲染层，保存后刷新重渲染）
            doc("titleRaw") = docTitle
            doc("reporter") = docRep
            doc("gjdata") = docGj
            ' 就地编辑口径：repUid/repMain=主记者（改派目标）；tagIds=当前标签 id CSV
            ' （面板回显按分类岛自行分组；显示串仍是「主、合作」组合与顿号标签串）
            doc("repUid") = repUidV
            doc("repMain") = docRepMain
            doc("repSubIds") = repSubIds
            doc("tagIds") = tagIdsBuf
            doc("doctype") = docTypeV
            doc("status") = docStatusV
            doc("tags") = tagBuf
            doc("docid") = curId
            doc("content") = docContent
            ' 每篇自带标题（切割后每张自洽）：仅模板表头占位符展开
            ' （{sitename}/{date}/{title}），不再附带记录号——单据标识由标题/日期承担
            ' 【表头前缀开关】模板 headprefix=1 时表头 {title} 取「带前缀标题」
            ' （docTitleShow，与「稿件标题」取值单元格同串）；默认 0 仍取原稿标题
            docHeadTitle = docTitle
            If UBound(tplArr) >= 7 Then
                If tplArr(7) = 1 Then docHeadTitle = docTitleShow
            End If
            cellHead = RnHeadText(tplArr(2), siteName, docGj, docHeadTitle)
            If outCount <= 99 Then
                forms(outCount) = RnXlsCells(tplArr, doc, cellHead, paperV)
                outCount = outCount + 1
            End If
        Else
            rsL.Close
            Set rsL = Nothing
        End If
    Next
End Sub

' 审播单行块渲染：把模板行定义 + 稿件数据渲染为「行块数组」——
' 每元素 Array(行高px, 单元格 HTML 串)。
' 【统一列网格】所有行一律「说明列｜内容列」结构，绝不使用「标签：值」合并式
' 单元格：先统计模板的最大对数 maxPairs（同一行可写多个「标签|取值键」，以 ; 分隔），
' 网格列数 = maxPairs × 2；对数不足的行由**最后一个内容单元格跨列补齐**
' （colspan = 缺额×2 + 1），使各列上下严格对齐、不留悬空空格。
' 宽度按纸面百分比（说明列 18%，内容列均分剩余）自适应页面，避免固定像素导致的
' 半页空白与贴边。**行高按线下表单的书写空间对齐**（取值键语义，多键行取最大值）：
'   title   = 200px ≈ 52.9mm（**≥1/4 张 A5**：A5 高 210mm 的四分之一为 52.5mm，
'             线下表格为长标题预留的纸面；行高为下限，长标题换行会自动撑高）
'   blank   = 单键 56px / 多键 52px（手签行）
'   content = 96px（正文区）
'   数据行  = 40px ≈ 10.6mm（记者、播出时间等已有数据行——线下表单比空行更宽裕）
' doc 为 Dictionary：title/reporter/gjdata/doctype/tags/status/docid/content
Function RnXlsCells(ByVal tplArr, ByVal doc, ByVal headLine, ByVal paper)
    Dim rows(), rc, lines, li, row, pairs, pi, pr, lbl, key, cells, tall
    Dim np, maxPairs, gridCols, lblPct, valPct, used, span, sumH, targetH, fi
    Dim hKey, hWant, edAttr
    lines = Split(Replace(tplArr(3) & "", vbCr, ""), vbLf)
    ' —— 第一遍：统计最大对数（决定统一网格列数）——
    maxPairs = 1
    For li = 0 To UBound(lines)
        row = Trim(lines(li))
        If row <> "" Then
            pairs = Split(row, ";")
            np = 0
            For pi = 0 To UBound(pairs)
                If Trim(pairs(pi)) <> "" Then np = np + 1
            Next
            If np > maxPairs Then maxPairs = np
        End If
    Next
    gridCols = maxPairs * 2
    If maxPairs > 1 Then
        lblPct = 18
    Else
        lblPct = 22
    End If
    valPct = (100 - maxPairs * lblPct) \ maxPairs

    ReDim rows(63)
    rc = 0
    ' 表头行（整行合并）：模板表头（{sitename}/{date}/{title} 已展开），
    ' 作单据标题——加高加粗居中（不再带记录号）
    rows(rc) = Array(34, "<td colspan=""" & gridCols & """ class=""rdx-head"">" & RnHTM(headLine) & "</td>")
    rc = rc + 1
    For li = 0 To UBound(lines)
        row = Trim(lines(li))
        If row <> "" And rc <= 62 Then
            pairs = Split(row, ";")
            np = 0
            For pi = 0 To UBound(pairs)
                If Trim(pairs(pi)) <> "" Then np = np + 1
            Next
            cells = ""
            tall = 24
            used = 0
            For pi = 0 To UBound(pairs)
                pr = Trim(pairs(pi))
                If pr <> "" Then
                    used = used + 1
                    lbl = pr
                    key = ""
                    If InStr(pr, "|") > 0 Then
                        lbl = Trim(Left(pr, InStr(pr, "|") - 1))
                        key = Trim(Mid(pr, InStr(pr, "|") + 1))
                    End If
                    ' 行高需求按取值键语义给定（多键行取最大，避免后写的短键压低）
                    hKey = LCase(key)
                    Select Case hKey
                        Case "title"
                            hWant = 200
                        Case "blank"
                            hWant = 52
                            If np = 1 Then hWant = 56
                        Case "content"
                            hWant = 96
                        Case Else
                            hWant = 40
                    End Select
                    If hWant > tall Then tall = hWant
                    ' 说明列（统一窄列）
                    cells = cells & "<td class=""rdx-label"" style=""width:" & lblPct & "%"">" & RnHTM(lbl) & "</td>"
                    ' 内容列编辑属性（docform_print 快速编辑定位用）：可编辑键 =
                    ' title（data-raw=原稿标题，前缀属渲染层）/ gjdata / status /
                    ' doctype / reporter（data-uid=主记者 id）/ tags（data-tids=id CSV）；
                    ' blank/content/docid 不可编辑；xls/html 下载出口带上属性亦无害
                    edAttr = ""
                    Select Case hKey
                        Case "title"
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""title"" data-raw=""" & RnHTM(doc("titleRaw") & "") & """"
                        Case "gjdata"
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""gjdata"""
                        Case "status"
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""status"""
                        Case "doctype"
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""doctype"""
                        Case "reporter"
                            ' data-uid=主记者 id、data-subs=合作记者 id CSV（面板回显）；
                            ' 显示串仍是「主、合作」组合，保存按 rm/rc 全量同步绑定
                            ' （原主记者绑定保留——其用稿分不丢，语义与编辑页代传一致）
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""reporter"" data-uid=""" & RnHTM(doc("repUid") & "") & """ data-repmain=""" & RnHTM(doc("repMain") & "") & """ data-subs=""" & RnHTM(doc("repSubIds") & "") & """"
                        Case "tags"
                            ' data-tids=当前标签 id CSV（面板回显）；id 分组由分类岛在 JS 侧完成
                            edAttr = " data-doc=""" & RnHTM(doc("docid") & "") & """ data-k=""tags"" data-tids=""" & RnHTM(doc("tagIds") & "") & """"
                    End Select
                    ' 内容列：对数不足时末格跨列补齐，保证列网格对齐
                    span = 1
                    If used = np Then span = (maxPairs - np) * 2 + 1
                    If span > 1 Then
                        cells = cells & "<td class=""rdx-val""" & edAttr & " colspan=""" & span & """>" & RnFormVal(key, doc) & "</td>"
                    Else
                        cells = cells & "<td class=""rdx-val""" & edAttr & " style=""width:" & valPct & "%"">" & RnFormVal(key, doc) & "</td>"
                    End If
                End If
            Next
            If cells = "" Then
                cells = "<td class=""rdx-label"" style=""width:" & lblPct & "%"">&nbsp;</td>"
                cells = cells & "<td class=""rdx-val"" colspan=""" & (gridCols - 1) & """>&nbsp;</td>"
            End If
            rows(rc) = Array(tall, cells)
            rc = rc + 1
        End If
    Next
    ' —— 余量填充行：使每篇自然高度贴近其版面（横向=整页高、纵向=页高之半），
    '    与打印视图的「撑满纸面」一致；excel 下也不会顶部堆叠留大片空白 ——
    sumH = 0
    For fi = 0 To rc - 1
        sumH = sumH + rows(fi)(0)
    Next
    targetH = 670
    If RnValLng(paper) = 1 Then targetH = 480
    If targetH - sumH > 8 And rc <= 62 Then
        rows(rc) = Array(targetH - sumH, "<td colspan=""" & gridCols & """ class=""rdx-fill"">&nbsp;</td>")
        rc = rc + 1
    End If
    ' 裁剪尾部空元素（ReDim(63) 预分配会留 100+ 空槽，渲染端按 UBound 遍历
    ' 会输出 height:px 的幽灵行并吞掉撑满余量——必须裁到实际行数）
    If rc > 0 Then ReDim Preserve rows(rc - 1)
    RnXlsCells = rows
End Function

' 组装审播单**可打印 HTML 文档**（浏览器打印/另存 PDF 用；自包含内联样式）：
'   · paper=0 横向：每页左右两篇（中间虚线为切割参考，竖切）
'   · paper=1 纵向：每页上下两篇（中间虚线为切割参考，横切）
'   · 供「打印 / 另存为 PDF」与「下载 HTML」两条出口共用；Word/WPS 不再参与排版
' 【背景】G3PDF 原生库实测无法渲染中文（字体注册表仅 14 个核心拉丁字体；
'   SetFont 传 TTF/TTC 路径报 "undefined font"；兼容层 Fonts(name) 恒解析 Helvetica），
'   故 PDF 出口采用浏览器打印引擎（字形与版式均可靠）。
Function RnRenderDocFormHtml(ByRef forms, ByVal n, ByVal paper, ByVal docName, ByVal siteName, ByVal toolbarHtml)
    Dim h, body, i, k, portrait, orient, rowsX, tblA, tblB, spCols
    portrait = (RnValLng(paper) = 1)
    If portrait Then
        orient = "portrait"
        spCols = 2
    Else
        orient = "landscape"
        spCols = 5
    End If
    body = ""
    i = 0
    Do While i < n
        body = body & "<div class=""rdx-page"">"
        If portrait Then
            body = body & "<table class=""rdx-sheet"">"
            rowsX = forms(i)
            tblA = ""
            For k = 0 To UBound(rowsX)
                tblA = tblA & "<tr style=""height:" & rowsX(k)(0) & "px"">" & rowsX(k)(1) & "</tr>"
            Next
            body = body & "<tr><td class=""rdx-cell""><table class=""rdx-form"">" & tblA & "</table></td></tr>"
            If i + 1 < n Then
                rowsX = forms(i + 1)
                tblB = ""
                For k = 0 To UBound(rowsX)
                    tblB = tblB & "<tr style=""height:" & rowsX(k)(0) & "px"">" & rowsX(k)(1) & "</tr>"
                Next
                body = body & "<tr><td class=""rdx-cut-h""></td></tr>"
                body = body & "<tr><td class=""rdx-cell""><table class=""rdx-form"">" & tblB & "</table></td></tr>"
            End If
            body = body & "</table>"
        Else
            body = body & "<table class=""rdx-sheet""><tr>"
            rowsX = forms(i)
            tblA = ""
            For k = 0 To UBound(rowsX)
                tblA = tblA & "<tr style=""height:" & rowsX(k)(0) & "px"">" & rowsX(k)(1) & "</tr>"
            Next
            body = body & "<td class=""rdx-cell""><table class=""rdx-form"">" & tblA & "</table></td>"
            body = body & "<td class=""rdx-cut-v""></td>"
            If i + 1 < n Then
                rowsX = forms(i + 1)
                tblB = ""
                For k = 0 To UBound(rowsX)
                    tblB = tblB & "<tr style=""height:" & rowsX(k)(0) & "px"">" & rowsX(k)(1) & "</tr>"
                Next
                body = body & "<td class=""rdx-cell""><table class=""rdx-form"">" & tblB & "</table></td>"
            Else
                body = body & "<td class=""rdx-cell"">&nbsp;</td>"
            End If
            body = body & "</tr></table>"
        End If
        body = body & "</div>"
        i = i + 2
    Loop

    h = "<!DOCTYPE html><html lang=""zh-CN""><head><meta charset=""utf-8"">"
    h = h & "<title>" & RnHTM(docName) & "</title>"
    h = h & "<style>@page{size:A4 " & orient & ";margin:12mm;}"
    h = h & " body{margin:0;background:#e8e8e8;font-family:SimSun,""Microsoft YaHei"",serif;font-size:11pt;color:#000;}"
    ' 页盒 = 可打印区（A4 减 12mm 边距）；内衬 5mm 让表格不贴纸边（左右留白可见）
    h = h & " .rdx-page{width:273mm;margin:0 auto 6mm;padding:0 5mm;box-sizing:border-box;background:#fff;box-shadow:0 2px 8px rgba(0,0,0,.15);page-break-after:always;}"
    h = h & " .rdx-page:last-child{page-break-after:auto;}"
    h = h & " body.rdx-portrait .rdx-page{width:186mm;}"
    ' 表体固定页高：横向＝整页（并排两篇各占半宽整页高）；纵向＝上下两篇均分页高
    h = h & " .rdx-sheet{width:100%;height:182mm;border-collapse:collapse;}"
    h = h & " body.rdx-portrait .rdx-sheet{height:268mm;}"
    h = h & " .rdx-cell{vertical-align:top;padding:0;width:48%;height:100%;}"
    h = h & " .rdx-cut-v{width:8mm;border-left:1px dashed #999;}"
    h = h & " .rdx-cut-h{height:8mm;border-top:1px dashed #999;}"
    h = h & " .rdx-form{width:100%;height:100%;border-collapse:collapse;}"
    h = h & " .rdx-form td{border:1px solid #000;padding:2px 5px;vertical-align:middle;}"
    ' 单据标题：加高加粗居中（15pt），实线边框与表单同构
    h = h & " td.rdx-head{font-size:15pt;font-weight:700;text-align:center;border:1px solid #000;padding:3px 6px;}"
    h = h & " td.rdx-fill{border:1px solid #000;}"
    h = h & " td.rdx-title{font-weight:700;}"
    h = h & " td.rdx-label{background:#f2f2f2;font-weight:600;white-space:nowrap;}"
    h = h & " td.rdx-val{text-align:left;}"
    ' 工具栏：自包含文档不加载 Bulma，故按钮样式内置于本样式块；
    ' font-family 显式声明（UA 对未样式化 button 用默认字体，曾致与页面字体不一致）
    h = h & " .rdx-toolbar{position:sticky;top:0;z-index:9;background:#fff;border-bottom:1px solid #ddd;padding:.6rem 1rem;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;font-family:""Microsoft YaHei"",SimSun,system-ui,sans-serif;}"
    h = h & " .rdx-toolbar .rt-btn{display:inline-flex;align-items:center;gap:.3rem;padding:.35rem .9rem;border:1px solid #ddd;border-radius:4px;background:#f2f2f2;color:#333;text-decoration:none;font-size:.875rem;font-family:inherit;cursor:pointer;}"
    h = h & " .rdx-toolbar .rt-btn:hover{filter:brightness(.96);}"
    h = h & " .rdx-toolbar .rt-btn.rt-primary{background:#1d5caf;border-color:#1d5caf;color:#fff;}"
    h = h & " .rdx-toolbar .rt-meta{font-size:.8125rem;color:#666;margin-left:auto;}"
    h = h & " @media print{body{background:#fff;} .rdx-page{width:auto;margin:0;box-shadow:none;} .rdx-toolbar{display:none !important;}}"
    h = h & "</style></head><body class=""rdx-body"
    If portrait Then h = h & " rdx-portrait"
    h = h & """>"
    If toolbarHtml & "" <> "" Then h = h & toolbarHtml
    h = h & body & "</body></html>"
    RnRenderDocFormHtml = h
End Function

' 组装审播单 xls 工作表（Excel 兼容 HTML）：
'   · paper=0 横向：每行两篇并列（中间空列＝切割位，沿中线竖切）
'   · paper=1 纵向：上下两篇（中间空行＝切割位，沿中线横切）
'   · 打印设置：A4(PaperSizeIndex 9)、方向随模板、页边距 0.3~0.4in、
'     适配页宽(FitWidth 1)、隐藏网格线
Function RnRenderDocFormXls(ByRef forms, ByVal n, ByVal paper, ByVal docName, ByVal siteName)
    Dim h, body, i, k, portrait, orient, rowsA, rowsB, spCols, tblA, tblB
    portrait = (RnValLng(paper) = 1)
    If portrait Then
        orient = "Portrait"
        spCols = 1
    Else
        orient = "Landscape"
        spCols = 3
    End If
    body = ""
    i = 0
    Do While i < n
        ' 每篇包进内层表格：内层承载统一的 2×maxPairs 列网格（colspan 相对内层一致），
        ' 外层只负责「左右两栏（横向）/ 上下两行（纵向）」与切割位
        If portrait Then
            rowsA = forms(i)
            tblA = ""
            For k = 0 To UBound(rowsA)
                tblA = tblA & "<tr style=""height:" & rowsA(k)(0) & "px"">" & rowsA(k)(1) & "</tr>"
            Next
            body = body & "<tr><td class=""rdx-cell""><table style=""width:100%"" border=""0"" cellspacing=""0"" cellpadding=""0"">" & tblA & "</table></td></tr>"
            If i + 1 < n Then
                body = body & "<tr style=""height:18px""><td class=""rdx-cut"">&nbsp;</td></tr>"
                rowsB = forms(i + 1)
                tblB = ""
                For k = 0 To UBound(rowsB)
                    tblB = tblB & "<tr style=""height:" & rowsB(k)(0) & "px"">" & rowsB(k)(1) & "</tr>"
                Next
                body = body & "<tr><td class=""rdx-cell""><table style=""width:100%"" border=""0"" cellspacing=""0"" cellpadding=""0"">" & tblB & "</table></td></tr>"
            End If
        Else
            rowsA = forms(i)
            tblA = ""
            For k = 0 To UBound(rowsA)
                tblA = tblA & "<tr style=""height:" & rowsA(k)(0) & "px"">" & rowsA(k)(1) & "</tr>"
            Next
            body = body & "<tr><td class=""rdx-cell""><table style=""width:100%"" border=""0"" cellspacing=""0"" cellpadding=""0"">" & tblA & "</table></td>"
            body = body & "<td class=""rdx-spacer"">&nbsp;</td>"
            If i + 1 < n Then
                rowsB = forms(i + 1)
                tblB = ""
                For k = 0 To UBound(rowsB)
                    tblB = tblB & "<tr style=""height:" & rowsB(k)(0) & "px"">" & rowsB(k)(1) & "</tr>"
                Next
                body = body & "<td class=""rdx-cell""><table style=""width:100%"" border=""0"" cellspacing=""0"" cellpadding=""0"">" & tblB & "</table></td>"
            Else
                body = body & "<td class=""rdx-cell"">&nbsp;</td>"
            End If
            body = body & "</tr>"
        End If
        body = body & "<tr style=""height:14px""><td colspan=""" & spCols & """ class=""rdx-cut"">&nbsp;</td></tr>"
        i = i + 2
    Loop

    h = "<html xmlns:o=""urn:schemas-microsoft-com:office:office"" xmlns:x=""urn:schemas-microsoft-com:office:excel"" xmlns=""http://www.w3.org/TR/REC-html40""><head>"
    h = h & "<meta charset=""utf-8""><title>" & RnHTM(docName) & "</title>"
    h = h & "<!--[if gte mso 9]><xml><x:ExcelWorkbook><x:ExcelWorksheets><x:ExcelWorksheet>"
    h = h & "<x:Name>审播单</x:Name><x:WorksheetOptions><x:PageSetup>"
    h = h & "<x:Layout x:Orientation=""" & orient & """/>"
    h = h & "<x:PageMargins x:Bottom=""0.6"" x:Left=""0.6"" x:Right=""0.6"" x:Top=""0.6""/>"
    h = h & "<x:Print><x:ValidPrinterInfo/><x:PaperSizeIndex>9</x:PaperSizeIndex>"
    h = h & "<x:HorizontalResolution>600</x:HorizontalResolution><x:VerticalResolution>600</x:VerticalResolution>"
    h = h & "<x:FitWidth>1</x:FitWidth><x:FitHeight>200</x:FitHeight><x:Scale>100</x:Scale></x:Print>"
    h = h & "</x:PageSetup><x:DoNotDisplayGridlines/><x:Selected/></x:WorksheetOptions>"
    h = h & "</x:ExcelWorksheet></x:ExcelWorksheets></x:ExcelWorkbook></xml><![endif]-->"
    h = h & "<style>@page{size:A4 " & LCase(orient) & ";margin:0.6in;mso-page-orientation:" & LCase(orient) & ";}"
    h = h & " body{font-family:SimSun,""Microsoft YaHei"",serif;font-size:11pt;color:#000;margin:0;}"
    h = h & " table{border-collapse:collapse;width:100%;}"
    h = h & " td{border:1px solid #000;padding:2px 5px;vertical-align:middle;}"
    h = h & " td.rdx-head{font-size:15pt;font-weight:700;text-align:center;border:1px solid #000;}"
    h = h & " td.rdx-fill{border:1px solid #000;}"
    h = h & " td.rdx-title{font-weight:700;}"
    h = h & " td.rdx-label{background:#f2f2f2;font-weight:600;white-space:nowrap;}"
    h = h & " td.rdx-val{text-align:left;}"
    h = h & " td.rdx-spacer{border:none;}"
    h = h & " td.rdx-cut{border:none;}"
    h = h & "</style></head><body><table border=""0"" cellspacing=""0"" cellpadding=""0"" style=""width:100%"">"
    ' 外层列宽全部用百分比（自适应纸面宽度，不留半页空白也不贴边）；
    ' 内层每篇的列宽比由行块单元格上的 style 提供（说明列 18%）
    If portrait Then
        h = h & "<colgroup><col style=""width:100%""></colgroup>"
    Else
        h = h & "<colgroup><col style=""width:49%""><col style=""width:2%""><col style=""width:49%""></colgroup>"
    End If
    h = h & body & "</table></body></html>"
    RnRenderDocFormXls = h
End Function

' 审播单模板装载：返回 Array(id, name, headtext, rowdef, remark, paper, titleprefix)；
' paper：0=横向 A4（左右两栏）1=纵向 A4（上下两篇）；不存在返回 Empty
' titleprefix：标题前缀令牌（{platform}{type}{col}，与串联单同款，留空=不带前缀）
' headprefix：表头 {title} 是否带前缀（1=带，0=仅原稿标题）；位于 tplArr(7)
Function RnFormTplById(ByVal tid)
    Dim rs, tidL
    tidL = RnValLng(tid)
    If tidL <= 0 Then Exit Function
    Set rs = RnQ("SELECT id, name, headtext, rowdef, paper+0 AS paperNum, remark, titleprefix, headprefix+0 AS hpNum FROM docform_tpl WHERE id=" & tidL)
    If rs.EOF Then
        rs.Close
        Set rs = Nothing
        Exit Function
    End If
    RnFormTplById = Array(CLng(rs("id") & ""), rs("name") & "", rs("headtext") & "", rs("rowdef") & "", rs("remark") & "", CLng(rs("paperNum") & ""), rs("titleprefix") & "", CLng(rs("hpNum") & ""))
    rs.Close
    Set rs = Nothing
End Function

' 【已废弃】doc 版审播单拼版（每页两篇 A5 对切）已由 xls 输出取代，见 RnRenderDocFormXls；
' 相关 pd 函数与样式一并移除，避免库内死代码抬高各宿主页合并单元体积。

' 栏目登记（INSERT IGNORE 幂等；超长/空名静默忽略）
Sub RnColRegister(ByVal colName)
    Dim nm
    nm = Trim(colName & "")
    If nm = "" Or Len(nm) > 50 Then Exit Sub
    RnWrite "INSERT IGNORE INTO rundown_col (name) VALUES ('" & RnSqlStr(nm) & "')"
End Sub

' —— Word 兼容 .doc 文档外壳（导出端点用；BOM 由前端下载时前置）——
' paper：0 横向 A4（默认）/ 1 纵向 A4
Function RnWordDocHtml(ByVal title, ByVal bodyHtml, ByVal paper)
    Dim h, sizeCss
    If RnValLng(paper) = 1 Then
        sizeCss = "portrait"
    Else
        sizeCss = "landscape"
    End If
    h = "<html xmlns:o=""urn:schemas-microsoft-com:office:office"" xmlns:w=""urn:schemas-microsoft-com:office:word"" xmlns=""http://www.w3.org/TR/REC-html40""><head>"
    h = h & "<meta charset=""utf-8""><title>" & RnHTM(title) & "</title>"
    h = h & "<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->"
    h = h & "<style>@page{size:A4 " & sizeCss & ";margin:1.8cm;}"
    h = h & " body{font-family:SimSun,""Microsoft YaHei"",serif;font-size:12pt;color:#000;}"
    h = h & " h1{font-size:18pt;text-align:center;margin:0 0 8px;}"
    h = h & " table.rd-table{border-collapse:collapse;width:100%;}"
    h = h & " .rd-table th,.rd-table td{border:1px solid #000;padding:7px 8px;}"
    h = h & " .rd-table th{background:#eee;}"
    h = h & " .rd-sign-name{font-weight:600;} .rd-sign-box{text-align:center;}"
    h = h & " .rd-c-title{text-align:left;} .rd-sign{margin-top:14px;} .rd-sign-item{margin-right:28px;}"
    h = h & "</style></head><body>" & bodyHtml & "</body></html>"
    RnWordDocHtml = h
End Function

' —— 时长（分/秒）解析、规整与合计 ——
' 入库口径统一 m:ss（如 1:30、95:00）；空串保持空串（未填不算错误）。
' 可识别写法：m:ss ／ X分Y秒 ／ X分 ／ Y秒 ／ 纯数字
'   （≤2 位=秒；3~4 位时后两位 <60 视为 m:ss，否则整体为秒）。
' 不可识别返回 -1（调用方据此提示/计数），全角冒号与空格自动规范化。
Function RnDurSec(ByVal s)
    Dim t, re, mt, d1, d2
    RnDurSec = -1
    t = Trim(s & "")
    If t = "" Then
        RnDurSec = 0
        Exit Function
    End If
    t = Replace(t, "：", ":")
    t = Replace(t, " ", "")
    t = Replace(t, "　", "")
    Set re = Crt("VBScript.RegExp")
    re.Global = False
    re.IgnoreCase = True
    ' m:ss
    re.Pattern = "^([0-9]{1,3}):([0-9]{1,2})$"
    Set mt = re.Execute(t)
    If mt.Count = 1 Then
        If CLng(mt(0).SubMatches(1)) < 60 Then
            RnDurSec = CLng(mt(0).SubMatches(0)) * 60 + CLng(mt(0).SubMatches(1))
        End If
        Exit Function
    End If
    ' X分Y秒
    re.Pattern = "^([0-9]{1,3})分([0-9]{1,2})秒$"
    Set mt = re.Execute(t)
    If mt.Count = 1 Then
        If CLng(mt(0).SubMatches(1)) < 60 Then
            RnDurSec = CLng(mt(0).SubMatches(0)) * 60 + CLng(mt(0).SubMatches(1))
        End If
        Exit Function
    End If
    ' X分
    re.Pattern = "^([0-9]{1,3})分$"
    Set mt = re.Execute(t)
    If mt.Count = 1 Then
        RnDurSec = CLng(mt(0).SubMatches(0)) * 60
        Exit Function
    End If
    ' Y秒
    re.Pattern = "^([0-9]{1,4})秒$"
    Set mt = re.Execute(t)
    If mt.Count = 1 Then
        RnDurSec = CLng(mt(0).SubMatches(0))
        Exit Function
    End If
    ' 纯数字
    re.Pattern = "^[0-9]{1,4}$"
    Set mt = re.Execute(t)
    If mt.Count = 1 Then
        If Len(t) <= 2 Then
            RnDurSec = CLng(t)
        Else
            d1 = Left(t, Len(t) - 2)
            d2 = Right(t, 2)
            If CLng(d2) < 60 Then
                RnDurSec = CLng(d1) * 60 + CLng(d2)
            Else
                RnDurSec = CLng(t)
            End If
        End If
    End If
End Function

' 规整为 m:ss；不可识别时原样返回（绝不丢用户输入）
Function RnDurNorm(ByVal s)
    Dim t, sec
    t = Trim(s & "")
    RnDurNorm = t
    If t = "" Then Exit Function
    sec = RnDurSec(t)
    If sec >= 0 Then RnDurNorm = (sec \ 60) & ":" & Right("0" & (sec Mod 60), 2)
End Function

' 秒数 → 中文可读（≥1 小时显示小时/分，否则分/秒）
Function RnDurHuman(ByVal sec)
    Dim n, m, s2
    n = 0
    If IsNumeric(sec) Then n = CLng(sec)
    If n < 0 Then n = 0
    m = n \ 60
    s2 = n Mod 60
    If m >= 60 Then
        RnDurHuman = (m \ 60) & " 小时 " & (m Mod 60) & " 分"
    Else
        RnDurHuman = m & " 分 " & s2 & " 秒"
    End If
End Function

' 合计时长：itemsArr 元素 it(7)=时长文本；返回总秒数，badCnt 出参为不可识别的非空条数
Function RnDurSum(ByRef itemsArr, ByVal itemCount, ByRef badCnt)
    Dim i, sec, tot
    tot = 0
    badCnt = 0
    For i = 0 To itemCount - 1
        sec = RnDurSec(itemsArr(i)(7))
        If sec < 0 Then
            badCnt = badCnt + 1
        Else
            tot = tot + sec
        End If
    Next
    RnDurSum = tot
End Function

' —— 纯文本导出（串联单文本版；格式由模板 txthead/txtitem 令牌自定义）——
' txthead（开头行令牌）：{sitename} 站点名 / {colname} 整单栏目 / {date} 播出日期 /
'   {duration} 总时长（XX 分 XX 秒）/ {title} 单据标题
' txtitem（条目行令牌）：{seq} 序号 / {title} 条目标题（已含拣稿前缀）/ {colname} 条目栏目 /
'   {dur} 条目时长（原样）/ {remark} 备注
' 空令牌整体消失（不留空括号/空顿号）；模式留空＝采用内置默认；
' 条目逐行 CRLF（Windows 记事本/剪贴板友好）
Function RnTextExport(ByVal tplArr, ByVal siteName, ByVal rdDate, ByVal rdTitle, ByVal rdCol, ByRef itemsArr, ByVal itemCount)
    Dim headP, itemP, out, i, it, line, durS, badN
    If Not IsArray(tplArr) Then Exit Function
    If UBound(tplArr) < 13 Then Exit Function
    headP = Trim(tplArr(12) & "")
    itemP = Trim(tplArr(13) & "")
    If headP = "" Then headP = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"
    If itemP = "" Then itemP = "{seq}. {title}"
    durS = RnDurHuman(RnDurSum(itemsArr, itemCount, badN))
    If badN > 0 Then durS = durS & "（另有 " & badN & " 条待核）"
    headP = Replace(headP, "{sitename}", siteName)
    headP = Replace(headP, "{colname}", rdCol & "")
    headP = Replace(headP, "{date}", rdDate & "")
    headP = Replace(headP, "{duration}", durS)
    headP = Replace(headP, "{title}", rdTitle & "")
    out = headP
    For i = 0 To itemCount - 1
        it = itemsArr(i)
        line = itemP
        line = Replace(line, "{seq}", CStr(i + 1))
        line = Replace(line, "{title}", it(5) & "")
        line = Replace(line, "{colname}", it(4) & "")
        line = Replace(line, "{dur}", it(7) & "")
        line = Replace(line, "{remark}", it(9) & "")
        out = out & vbCrLf & line
    Next
    RnTextExport = out
End Function

' —— JSON 字符串兜底序列化（G3JSON 不可用时；与 jsonout.asp 并存于不同页面）——
Function RnJsonStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, """", "\""")
    t = Replace(t, Chr(13), "\r")
    t = Replace(t, Chr(10), "\n")
    t = Replace(t, Chr(9), "\t")
    RnJsonStr = """" & t & """"
End Function
%>
