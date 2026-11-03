<%
' docplain.asp — doc 表可选结构与计分数据自适应（公共包含；依赖全局 conn 与 Session）
'
' 背景：
'   1. 搜索/旧稿标签化的正文匹配依赖 doc.DocPlain 生成列（STORED，剥离 HTML
'      标签与全部空白的纯文本，较逐行运行时正则约 28 倍提速）；标题匹配同理
'      依赖 doc.DocTitlePlain 生成列（剥离全部空白）——搜索的 WHERE 过滤与
'      「标题命中优先」排序每行都要算标题表达式，逐行正则 ×2 遍（COUNT+列表）
'      外加一次排序，生成列一次消除；
'   2. 计分采用「稿件 × 记者」粒度——支持一稿多记者并分别打分，权威数据存于
'      doc_reporters 表（doc_id, user_id, score）；历史单记者列 doc.score 已退役，
'      其数据由本模块一次性迁移后删除该列。
' 手动更换数据库时新库可能缺失上述结构，无条件引用会触发「Unknown column」。
'
' 自适应机制（EnsureDocColumns）：
'   1. 首次使用时查 INFORMATION_SCHEMA 判定 DocPlain 列与 doc_reporters 表
'      是否存在（表名/列名为代码常量，无注入面），结果缓存于 Session
'      （每会话仅检测一次，换库后重新登录即刷新）；
'   2. 缺失时自动补建：
'      - DocPlain：ALTER TABLE ADD STORED 生成列（值由表达式派生，无数据风险；
'        需要 MariaDB 10.2+/MySQL 5.7+ 与 ALTER 权限）；
'      - doc_reporters：CREATE TABLE IF NOT EXISTS，并从 doc.Reporter/doc.score
'        迁移历史单记者数据（NOT EXISTS 幂等，可重复执行）；迁移完成后删除
'        旧 doc.score 列（数据已转移，保留会误导）；
'   3. 补建失败（权限不足/版本过低）时静默降级——正文匹配回退运行时正则
'      （慢但正确），计分入口提示不可用，保证功能不因环境差异而中断。

' —— 日期变体安全格式化（引擎规避 2.3.22）——
' 2.3.22 起 ADODB 的 DATETIME 列返回 Date 变体（旧引擎为驱动层字符串），
' 直接 & "" 字符串化会得到美式 12 小时制（如 9/16/2026 9:39:30 AM），
' 且 Left(,10) 截断对 <input type="date"> 非法。以下助手对 Date 变体与
' 可解析字符串一律显式产出固定格式，杜绝区域设置差异。
Function FmtDate(ByVal v)
    ' → "yyyy-mm-dd"（HTML date 输入与 DB 字面量均安全）；不可解析返回空串
    Dim s
    s = ""
    If IsDate(v) Then
        s = Year(v) & "-" & Right("0" & Month(v), 2) & "-" & Right("0" & Day(v), 2)
    End If
    FmtDate = s
End Function

Function FmtDateTime(ByVal v)
    ' → "yyyy/mm/dd HH:mm"（列表展示用，24 小时制）
    Dim s
    s = ""
    If IsDate(v) Then
        s = Year(v) & "/" & Right("0" & Month(v), 2) & "/" & Right("0" & Day(v), 2) & _
            " " & Right("0" & Hour(v), 2) & ":" & Right("0" & Minute(v), 2)
    End If
    FmtDateTime = s
End Function

Function FmtDbDateTime(ByVal v)
    ' → "yyyy-mm-dd HH:mm:ss"（写库字面量用）；不可解析返回空串
    Dim s
    s = ""
    If IsDate(v) Then
        s = Year(v) & "-" & Right("0" & Month(v), 2) & "-" & Right("0" & Day(v), 2) & _
            " " & Right("0" & Hour(v), 2) & ":" & Right("0" & Minute(v), 2) & ":" & Right("0" & Second(v), 2)
    End If
    FmtDbDateTime = s
End Function

' 【中价值组件盘点 · 日期】客户端日期/月份参数守卫（savedoc gjdata 与
' docscore 系月份参数共用；mode="date" 校验 yyyy-m-d，mode="month" 校验
' yyyy-m）。RegExp 形状 + 区间 + DateSerial 滚动三重校验，合法值规范化
' 为零填充形式（接受非零填充），非法/空返回空串（调用方走既有 NULL/当月
' 回退分支）。探针 15+7 例全符合预期。
' 【引擎规避】本函数必须保持单一形态：同族两函数（GjdataNorm+MonthNorm）
' 并存于本合并单元会触发 axonvm 编译错（"Expected identifier, got
' CommentToken" 伪标至文件头注释行，实测 t_doc4 二分定位）；独立探针页
' 各自可编译，纯形态敏感，与 docscore_report 长链 1064/月份 500 同族
Function DateNorm(ByVal s, ByVal mode)
    Dim reD, aD, dD, yD, mD, ddD
    DateNorm = ""
    s = Trim(s & "")
    Set reD = Crt("VBScript.RegExp")
    If mode = "month" Then
        reD.Pattern = "^\d{4}-\d{1,2}$"
    Else
        reD.Pattern = "^\d{4}-\d{1,2}-\d{1,2}$"
    End If
    If Not reD.Test(s) Then Exit Function
    aD = Split(s, "-")
    yD = CLng(aD(0))
    mD = CLng(aD(1))
    If mD < 1 Or mD > 12 Then Exit Function
    If mode = "month" Then
        DateNorm = yD & "-" & Right("0" & mD, 2)
        Set reD = Nothing
        Exit Function
    End If
    If UBound(aD) <> 2 Then Exit Function
    ddD = CLng(aD(2))
    If ddD < 1 Or ddD > 31 Then Exit Function
    dD = DateSerial(yD, mD, ddD)
    If Year(dD) <> yD Or Month(dD) <> mD Or Day(dD) <> ddD Then Exit Function
    DateNorm = yD & "-" & Right("0" & mD, 2) & "-" & Right("0" & ddD, 2)
    Set reD = Nothing
End Function

' 【CONN_MODE Stage B1e/B2】docplain 自用查询助手（Dp 前缀避免与宿主页
' HasCol/ValLng 重名冲突——admin_migrate 同单元编译）。双路：g3.Query 优先
' （g3conn 由宿主页提供），失败/不可用回退 ADODB conn；off 模式下 conn 为
' 响亮失败 stub，由本层 On Error Resume Next 捕获并按既有降级语义处理
Function DpValLng(ByVal v)
    If IsArray(v) Then
        DpValLng = 0
        Exit Function
    End If
    v = Trim(v & "")
    ' 块状分支（引擎单行 If/Then/Else 双分支有块栈损坏缺陷，全站禁用）
    If IsNumeric(v) Then
        DpValLng = CLng(v)
    Else
        DpValLng = 0
    End If
End Function

Function DpHasCol(ByVal tbl, ByVal col)
    Dim rs
    DpHasCol = False
    On Error Resume Next
    Set rs = Nothing
    If g3Ready Then Set rs = g3.Query("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & tbl & "' AND COLUMN_NAME='" & col & "'")
    If IsEmpty(rs) Then Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & tbl & "' AND COLUMN_NAME='" & col & "'")
    If Err.Number = 0 Then
        If Not rs.EOF Then DpHasCol = (DpValLng(rs("cnt") & "") > 0)
        rs.Close
        Set rs = Nothing
    Else
        Err.Clear
    End If
    On Error GoTo 0
End Function

Function DpHasTbl(ByVal tbl)
    Dim rs
    DpHasTbl = False
    On Error Resume Next
    Set rs = Nothing
    If g3Ready Then Set rs = g3.Query("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & tbl & "'")
    If IsEmpty(rs) Then Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='" & tbl & "'")
    If Err.Number = 0 Then
        If Not rs.EOF Then DpHasTbl = (DpValLng(rs("cnt") & "") > 0)
        rs.Close
        Set rs = Nothing
    Else
        Err.Clear
    End If
    On Error GoTo 0
End Function

' 双路执行（幂等/计数差自校验语句专用；依赖单语句成败报告的调用方自行回查）
Sub W(ByVal sql)
    If g3Ready Then
        g3.Exec sql
    Else
        conn.Execute sql
    End If
End Sub

' 结构增补（DDL）：g3.Exec + DpHasCol 回查确认，未确认回退 ADODB 原语句
' （ADODB 在调用方 OERN 下正确抛 Err，保持既有降级语义）
Sub EnsureColG3(ByVal tbl, ByVal col, ByVal ddl, ByRef createdList)
    If DpHasCol(tbl, col) Then Exit Sub
    If g3Ready Then
        g3.Exec ddl
        If Not DpHasCol(tbl, col) Then conn.Execute ddl
    Else
        conn.Execute ddl
    End If
    If Not DpHasCol(tbl, col) Then Err.Clear
End Sub

' 检测并按需补建：无返回值，结果写入 Session("DocPlainReady")/Session("ScoreReady")
Sub EnsureDocColumns()
    Dim rs, hasPlain, hasRep, hasTitlePlain, nm
    hasPlain = False
    hasRep = False
    hasTitlePlain = False
    On Error Resume Next
    ' 【CONN_MODE Stage B2】探测走 G3DB，失败回退 ADODB（两路 SQL 一致）
    Set rs = Nothing
    If g3Ready Then Set rs = g3.Query("SELECT TABLE_NAME AS tn, COLUMN_NAME AS cn FROM INFORMATION_SCHEMA.COLUMNS" & _
                          " WHERE TABLE_SCHEMA = DATABASE()" & _
                          " AND (TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocPlain'" & _
                          "   OR TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocTitlePlain'" & _
                          "   OR TABLE_NAME = 'doc_reporters' AND COLUMN_NAME = 'doc_id')")
    If IsEmpty(rs) Then Set rs = conn.Execute("SELECT TABLE_NAME AS tn, COLUMN_NAME AS cn FROM INFORMATION_SCHEMA.COLUMNS" & _
                          " WHERE TABLE_SCHEMA = DATABASE()" & _
                          " AND (TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocPlain'" & _
                          "   OR TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocTitlePlain'" & _
                          "   OR TABLE_NAME = 'doc_reporters' AND COLUMN_NAME = 'doc_id')")
    Do While Not rs.EOF
        nm = rs("tn") & "" & "." & rs("cn") & ""
        If nm = "doc.DocPlain" Then hasPlain = True
        If nm = "doc.DocTitlePlain" Then hasTitlePlain = True
        If nm = "doc_reporters.doc_id" Then hasRep = True
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        Session("DocPlainReady") = False
        Session("TitlePlainReady") = False
        Session("ScoreReady") = False
        On Error GoTo 0
        Exit Sub
    End If

    If Not hasPlain Then
        ' 【CONN_MODE Stage B2】DDL 经 W 双路 + DpHasCol 回查（g3.Exec 失败
        ' 静默——探针实证；回查未确认按原降级语义置 Err 清理）
        W "ALTER TABLE doc ADD COLUMN DocPlain mediumtext" & _
          " GENERATED ALWAYS AS (regexp_replace(regexp_replace(coalesce(DocContent,''),'<[^>]+>',' '),'[[:space:]　]+','')) STORED"
        If Err.Number = 0 And DpHasCol("doc", "DocPlain") Then
            hasPlain = True
        Else
            Err.Clear
        End If
    End If

    ' 标题剥离列：与搜索页 StripSpace 口径一致（仅剥空白，不剥 HTML——标题不含标签）
    If Not hasTitlePlain Then
        W "ALTER TABLE doc ADD COLUMN DocTitlePlain mediumtext" & _
          " GENERATED ALWAYS AS (regexp_replace(coalesce(DocTitle,''),'[[:space:]　]+','')) STORED"
        If Err.Number = 0 And DpHasCol("doc", "DocTitlePlain") Then
            hasTitlePlain = True
        Else
            Err.Clear
        End If
    End If

    If Not hasRep Then
        W "CREATE TABLE IF NOT EXISTS doc_reporters (" & _
          "doc_id int NOT NULL," & _
          "user_id int NOT NULL," & _
          "score decimal(4,1) NULL," & _
          "PRIMARY KEY (doc_id, user_id)," & _
          "KEY FK_dr_user (user_id)," & _
          "CONSTRAINT FK_dr_doc FOREIGN KEY (doc_id) REFERENCES doc (id) ON DELETE CASCADE ON UPDATE NO ACTION," & _
          "CONSTRAINT FK_dr_user FOREIGN KEY (user_id) REFERENCES oauser (id) ON DELETE CASCADE ON UPDATE NO ACTION" & _
          ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
        If Err.Number = 0 And DpHasTbl("doc_reporters") Then
            hasRep = True
        Else
            Err.Clear
        End If
    End If

    If hasRep Then
        ' doc_reporters 就绪后：迁移历史单记者计分（doc.score → doc_reporters.score），
        ' 迁移完成后删除旧列（旧列与新表并存会造成双权威数据源）
        Dim hasOldScore
        hasOldScore = False
        ' 【CONN_MODE Stage B2】探测双路（g3 优先/ADODB 回退）
        Set rs = Nothing
        If g3Ready Then Set rs = g3.Query("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                              " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'doc' AND COLUMN_NAME = 'score'")
        If IsEmpty(rs) Then Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                              " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'doc' AND COLUMN_NAME = 'score'")
        If Err.Number = 0 Then
            hasOldScore = (CLng(rs("cnt") & "") > 0)
            rs.Close
            Set rs = Nothing
        Else
            Err.Clear
            On Error GoTo 0
            Exit Sub
        End If

        If hasOldScore Then
            ' 迁移分两步：先迁移全部绑定（含未打分稿件），再补历史分数值——
            ' 仅按 score IS NOT NULL 迁移会漏掉未打分稿件的记者绑定。
            ' INNER JOIN oauser：历史数据存在 Reporter 悬空（对应用户已删除），
            ' 无 FK 校验的直迁会因约束失败整批回滚。
            ' 【CONN_MODE Stage B2】本块保留 conn：一次性历史数据迁移，语句间
            ' Err 链决定是否 DROP 旧列——off 模式下经 stub 响亮失败降级为
            ' 「旧列保留、迁移跳过」，绝不因静默失败丢历史分数
            conn.Execute "INSERT INTO doc_reporters (doc_id, user_id)" & _
                         " SELECT d.id, d.Reporter FROM doc d" & _
                         " INNER JOIN oauser u ON u.id = d.Reporter" & _
                         " WHERE NOT EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id = d.Reporter)"
            If Err.Number = 0 Then
                conn.Execute "UPDATE doc_reporters dr INNER JOIN doc d ON d.id = dr.doc_id AND d.Reporter = dr.user_id" & _
                             " SET dr.score = d.score WHERE d.score IS NOT NULL"
                If Err.Number = 0 Then
                    conn.Execute "ALTER TABLE doc DROP COLUMN score"
                    If Err.Number <> 0 Then Err.Clear   ' 删除失败不影响计分（仅遗留弃用列）
                Else
                    Err.Clear   ' 分数补迁失败：绑定已迁移，旧列保留待下次
                End If
            Else
                Err.Clear
            End If
        End If

        ' 兜底：已绑定 doc_reporters 但 doc.Reporter 为空的行（历史一致性），回填首记者
        ' 【CONN_MODE Stage B2】幂等 UPDATE 双路下发
        W "UPDATE doc d SET d.Reporter = (SELECT MIN(dr.user_id) FROM doc_reporters dr WHERE dr.doc_id = d.id)" & _
          " WHERE d.Reporter IS NULL AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id = d.id)"
        If Err.Number <> 0 Then Err.Clear
    End If
    On Error GoTo 0

    ' —— 协作层自适应（分支 feature/collab-edit）：ver 乐观锁列 + 版本快照表 + 编辑软锁表 ——
    ' 独立于计分层：补建失败仅关闭协作特性（Session("CollabReady")=False），不影响计分
    Dim hasVer, hasRev, hasLock
    hasVer = False : hasRev = False : hasLock = False
    On Error Resume Next
    ' 【CONN_MODE Stage B2】探测双路（g3 优先/ADODB 回退）
    Set rs = Nothing
    If g3Ready Then Set rs = g3.Query("SELECT TABLE_NAME AS tn, COLUMN_NAME AS cn FROM INFORMATION_SCHEMA.COLUMNS" & _
                          " WHERE TABLE_SCHEMA = DATABASE()" & _
                          " AND (TABLE_NAME = 'doc' AND COLUMN_NAME = 'ver'" & _
                          "   OR TABLE_NAME = 'doc_revisions' AND COLUMN_NAME = 'doc_id'" & _
                          "   OR TABLE_NAME = 'doc_edit_locks' AND COLUMN_NAME = 'doc_id')")
    If IsEmpty(rs) Then Set rs = conn.Execute("SELECT TABLE_NAME AS tn, COLUMN_NAME AS cn FROM INFORMATION_SCHEMA.COLUMNS" & _
                          " WHERE TABLE_SCHEMA = DATABASE()" & _
                          " AND (TABLE_NAME = 'doc' AND COLUMN_NAME = 'ver'" & _
                          "   OR TABLE_NAME = 'doc_revisions' AND COLUMN_NAME = 'doc_id'" & _
                          "   OR TABLE_NAME = 'doc_edit_locks' AND COLUMN_NAME = 'doc_id')")
    Do While Not rs.EOF
        nm = rs("tn") & "" & "." & rs("cn") & ""
        If nm = "doc.ver" Then hasVer = True
        If nm = "doc_revisions.doc_id" Then hasRev = True
        If nm = "doc_edit_locks.doc_id" Then hasLock = True
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
    If Err.Number <> 0 Then
        Err.Clear
        Session("CollabReady") = False
        On Error GoTo 0
    Else
        On Error GoTo 0
        If Not hasVer Then
            ' 乐观锁版本列：既有行按 DEFAULT 1 起版（【CONN_MODE Stage B2】W+回查）
            W "ALTER TABLE doc ADD COLUMN ver int NOT NULL DEFAULT 1"
            If Err.Number = 0 And DpHasCol("doc", "ver") Then
                hasVer = True
            Else
                Err.Clear
            End If
        End If
        If Not hasRev Then
            ' 版本快照：每次保存记录 diff 片段与新正文整份（供冲突对照与修改记录展示）
            ' （【CONN_MODE Stage B2】W+DpHasTbl 回查）
            W "CREATE TABLE IF NOT EXISTS doc_revisions (" & _
              "id int NOT NULL AUTO_INCREMENT," & _
              "doc_id int NOT NULL," & _
              "ver int NOT NULL," & _
              "editor_id int NOT NULL DEFAULT 0," & _
              "editor_name varchar(20) NOT NULL DEFAULT ''," & _
              "edit_time datetime NOT NULL," & _
              "diff_html mediumtext," & _
              "content mediumtext," & _
              "PRIMARY KEY (id)," & _
              "KEY FK_rev_doc (doc_id)" & _
              ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            If Err.Number = 0 And DpHasTbl("doc_revisions") Then
                hasRev = True
            Else
                Err.Clear
            End If
        End If
        If Not hasLock Then
            ' 编辑软锁：提示性登记（谁正在编辑），心跳超时自动失效；无外键——
            ' 锁是瞬态数据，用户/稿件删除不应牵联清理
            ' （【CONN_MODE Stage B2】W+DpHasTbl 回查）
            W "CREATE TABLE IF NOT EXISTS doc_edit_locks (" & _
              "doc_id int NOT NULL," & _
              "user_id int NOT NULL," & _
              "user_name varchar(20) NOT NULL DEFAULT ''," & _
              "hb_time datetime NOT NULL," & _
              "PRIMARY KEY (doc_id, user_id)," & _
              "KEY idx_lock_doc (doc_id)" & _
              ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            If Err.Number = 0 And DpHasTbl("doc_edit_locks") Then
                hasLock = True
            Else
                Err.Clear
            End If
        End If
        Session("CollabReady") = (hasVer And hasRev And hasLock)
    End If

    Session("DocPlainReady") = hasPlain
    Session("TitlePlainReady") = hasTitlePlain
    Session("ScoreReady") = hasRep
End Sub

' 正文匹配表达式：有生成列用列名（快）；无列回退为与生成列定义完全一致的
' 运行时正则（慢但结果相同，保证功能与口径不因环境差异而变）。
' 命名为 ContentPlainExprOf 以避免与宿主页自身的同名包装函数冲突
Function ContentPlainExprOf()
    If IsEmpty(Session("DocPlainReady")) Then
        EnsureDocColumns
    End If
    If Session("DocPlainReady") Then
        ContentPlainExprOf = "DocPlain"
    Else
        ContentPlainExprOf = "REGEXP_REPLACE(REGEXP_REPLACE(COALESCE(DocContent,''),'<[^>]+>',' '),'[[:space:]　]+','')"
    End If
End Function

' 标题匹配表达式：有 DocTitlePlain 生成列用列名（搜索 WHERE 过滤与「标题命中
' 优先」排序每行都要求值，生成列免逐行正则）；无列回退为与生成列定义完全一致
' 的运行时正则（慢但结果相同）。独立于 DocPlainReady——两列补建成败互不牵连
Function TitlePlainExprOf()
    If IsEmpty(Session("TitlePlainReady")) Then
        EnsureDocColumns
    End If
    If Session("TitlePlainReady") Then
        TitlePlainExprOf = "DocTitlePlain"
    Else
        TitlePlainExprOf = "REGEXP_REPLACE(COALESCE(DocTitle,''),'[[:space:]　]+','')"
    End If
End Function

' doc_reporters 表是否就绪（首查时顺带完成 EnsureDocColumns）
Function ScoreReady()
    If IsEmpty(Session("ScoreReady")) Then
        EnsureDocColumns
    End If
    ScoreReady = Session("ScoreReady")
End Function

' —— 标签三分类（kind：1 平台 / 2 类型 / 3 专栏）——
' tags.kind 列是否就绪（首查时顺带补建；供编辑/保存等读写方判定）
Function TagKindReady()
    If IsEmpty(Session("TagKindReady")) Then
        EnsureTagKind
    End If
    TagKindReady = (Session("TagKindReady") = True)
End Function

' tags.kind 自适应补建：缺失才 ALTER（幂等）；**只有成功才写 Session**——
' 失败留空 → 下一请求重试（并发首触丢写自愈）。ADODB off 模式下若 g3 不可用，
' W 触到 stub 的异常被 OERN 吸收，判定为未就绪，页面按「全部当专栏」降级不报错。
' 判定统一用「= True」（空值与 False 均视为未就绪）
Sub EnsureTagKind()
    On Error Resume Next
    Err.Clear
    If Not DpHasCol("tags", "kind") Then
        W "ALTER TABLE tags ADD COLUMN kind tinyint NOT NULL DEFAULT 3"
    End If
    Err.Clear
    On Error GoTo 0
    If DpHasCol("tags", "kind") Then Session("TagKindReady") = True
End Sub

' 协作层是否就绪（doc.ver 乐观锁 + doc_revisions 快照 + doc_edit_locks 软锁）
Function CollabReady()
    If IsEmpty(Session("CollabReady")) Then
        EnsureDocColumns
    End If
    CollabReady = Session("CollabReady")
End Function

' —— 修改痕迹（feature/collab-edit）——
' 存储格式（revDiff）：前端 diff-match-patch 对新旧正文【纯文本】做 diff 后，
' 每个操作输出「类型 \x1F 文本」，操作间以 \x1E 分隔；类型 E=相同 D=删除 I=插入。
' 只存纯文本（无任何标签），展示端在此转义并包 del/ins——XSS 天然免疫。

' 入库前清洗：剥全部控制字符（仅保留 \x1E/\x1F 分隔符与 \t）。
' 【09-24 约束解除】引擎原生 VBScript.RegExp（Go RE2）单遍 Replace：
' 取反字符类 [^\t\x{1E}\x{1F}\x{20}-\x{FFFF}] 剥掉 0-8/10-29 控制符及
' 增补平面字符（原 AscW<0 口径含 emoji 一并剥除，新式等价，新旧对照
' 探针 6 例 EQUAL 实证）
Function SanitizeRevDiff(ByVal s)
    Dim re
    Set re = Crt("VBScript.RegExp")
    re.Pattern = "[^\t\x{1E}\x{1F}\x{20}-\x{FFFF}]"
    re.Global = True
    SanitizeRevDiff = re.Replace(s & "", "")
    Set re = Nothing
End Function

' 展示渲染：把 revDiff 文本转为带 del/ins 的 HTML（各段均经 HTMLEncode）
Function RenderRevDiff(ByVal diffText)
    Dim t, ops, i2, seg, kind, txt, out
    t = diffText & ""
    If Trim(t) = "" Then
        RenderRevDiff = ""
        Exit Function
    End If
    ops = Split(t, Chr(30))
    out = ""
    For i2 = 0 To UBound(ops)
        seg = ops(i2)
        If seg <> "" And InStr(seg, Chr(31)) > 0 Then
            kind = Left(seg, 1)
            txt = Mid(seg, 3)
            If kind = "D" Then
                out = out & "<del>" & Server.HTMLEncode(txt) & "</del>"
            ElseIf kind = "I" Then
                out = out & "<ins>" & Server.HTMLEncode(txt) & "</ins>"
            Else
                out = out & Server.HTMLEncode(txt)
            End If
        End If
    Next
    RenderRevDiff = out
End Function

' 判定 revDiff 是否含真实文本增删（存在 D/I 操作）——纯样式调整（wangeditor
' 颜色/加粗等标注不改文本）不产生 D/I，此类保存不落修改记录，避免噪音版本
Function RevDiffHasTextChange(ByVal diffText)
    Dim t, ops, i2
    t = diffText & ""
    RevDiffHasTextChange = False
    If Trim(t) = "" Then Exit Function
    ops = Split(t, Chr(30))
    For i2 = 0 To UBound(ops)
        If ops(i2) <> "" Then
            If Left(ops(i2), 1) = "D" Or Left(ops(i2), 1) = "I" Then
                RevDiffHasTextChange = True
                Exit Function
            End If
        End If
    Next
End Function

' 站点 YAML 取值（通用）：按 section.key 读取 config/site.yaml.asp 的文本值，
' 缺失时回退 fallback。解析口径与 conn/siteinfo 的 YAML 子集解析一致；文本
' 取自 conn.asp 的 SiteYamlRaw()（Application 缓存 + mtime 版本戳，规避并发
' 读盘失败）。（2.3.22 起供各页共用，替代各页内联解析副本——VM 常量池
' 规模敏感，集中一份解析器可压低包含页的编译体积）
Function SiteYamlValue(ByVal wantKey, ByVal fallback)
    Dim raw, rows, row, i, indent, t, pos, k, v, sec
    SiteYamlValue = fallback
    raw = SiteYamlRaw()
    If raw = "" Then Exit Function
    sec = ""
    rows = Split(Replace(raw, vbCr, ""), vbLf)
    For i = 0 To UBound(rows)
        row = rows(i)
        If Left(row, 2) = "' " Then
            row = Mid(row, 3)
        ElseIf row = "'" Then
            row = ""
        End If
        row = RTrim(row)
        If Trim(row) <> "" And Left(Trim(row), 1) <> "#" Then
            indent = (Left(row, 1) = " ")
            t = Trim(row)
            pos = InStr(t, ":")
            If pos > 0 Then
                k = Trim(Left(t, pos - 1))
                v = Trim(Mid(t, pos + 1))
                If Len(v) >= 2 And Left(v, 1) = """" And Right(v, 1) = """" Then
                    v = Mid(v, 2, Len(v) - 2)
                End If
                If v = "" And Not indent Then
                    sec = k
                ElseIf indent And sec & "." & k = wantKey Then
                    SiteYamlValue = v
                    Exit Function
                End If
            End If
        End If
    Next
End Function

' 稿件总分（站点设置）：读取 config/site.yaml.asp 的 site.score_total，
' 缺失/非法时回退默认 8 分；合法范围 1~100。每条稿件由编辑在该总分内
' 向主记与合作记者分配（合计须等于总分），超过三名记者的综合报道不计分。
Function ScoreTotal()
    Dim n
    ScoreTotal = 8
    n = SiteYamlValue("site.score_total", "")
    If IsNumeric(n) Then
        n = CLng(n)
        If n >= 1 And n <= 100 Then ScoreTotal = n
    End If
End Function
%>
