<%@ Language=VBScript CodePage=65001 %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="jsonout.asp"-->
<%
' admin_migrate.asp — 管理中心 · 迁移数据体检与转换（仅管理员）
'
' 背景：后续将再次从旧系统迁移数据补齐缺失内容，迁移库可能带回旧版结构与
'       旧的单人记者数据形态——
'         · doc 表缺新功能字段（DocPlain 生成列 / status / type / modder / modtime）；
'         · doc_reporters 绑定表缺失或与新稿件脱节（绑定行缺失/悬空）；
'         · doc.Reporter 单记者列被清零或指向已删除用户（列表显示「未知记者」、
'           记者本人无法打开稿件、计分无归属）。
' 机制（全部幂等，可随每次迁移后重复执行）：
'   一、结构体检与增补：manifest 逐项探测 INFORMATION_SCHEMA，缺失才建——
'       doc.DocPlain 生成列、doc_reporters 表（含旧 doc.score 数据一次性迁移，
'       由公共自适应层 docplain.asp 的 EnsureDocColumns 承担）、
'       doc.status/type/modder/modtime 列（补列后空值规范化：type→0 标准、
'       status→0 未审，modder/modtime 留空待审稿流程写入）；
'   二、数据转换（原子 INSERT...SELECT + NOT EXISTS / NOT EXISTS 去重防重）：
'       1. 悬空绑定清理：doc_reporters 中指向不存在稿件/用户的行；
'       2. 主记者绑定补全：稿件 Reporter 有效且绑定表缺该行 → 补绑定行；
'       3. 主记者自愈：Reporter 为 NULL/0/悬空且存在绑定的稿件 → 回填首记者
'          （比 savedoc.asp 保存时自愈多覆盖「悬空」形态，仅维护端执行）；
'       4. 新补列空值规范化（并入步骤一）。
' 未转换即退出（仅体检）无任何写库动作；探测 SQL 的表/列名均为代码常量，无注入面。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "migrate"

Dim act
act = Request.QueryString("act") & ""

' —— 〇、迁移准备（离线工具包下载 / 生成配置 / 导入后校验）——
' 本段只做参数校验与只读检查，不写数据库；工具包文件由 migrate/ 目录直链下载。
Dim tkList, tkDesc, tkRows, tkI, tkName, tkSize, tkFso, tkPath
Dim prepDone, prepQs, prepErr, prepRoot, prepMdb, prepHost, prepPort, prepDb, prepUser
Dim prepTick, prepVerdict, prepVerdictCls, prepFilled, prepFresh
prepDone = False : prepErr = "" : prepTick = False
prepRoot = "D:\Migrate" : prepHost = "127.0.0.1" : prepPort = "3306" : prepUser = "root"

' 单值校验：禁止换行/引号/尖括号/分号——生成文件与 URL 都要安全
Function PrepVal(ByVal s)
    Dim x
    x = Trim(s & "")
    If InStr(x, vbCr) > 0 Or InStr(x, vbLf) > 0 Or InStr(x, """") > 0 Or InStr(x, "'") > 0 _
       Or InStr(x, "<") > 0 Or InStr(x, ">") > 0 Or InStr(x, ";") > 0 Then
        PrepVal = ""
    Else
        PrepVal = x
    End If
End Function

If act = "prep" Then
    prepRoot = PrepVal(Request.Form("p_root") & "")
    prepMdb = PrepVal(Request.Form("p_mdb") & "")
    prepHost = PrepVal(Request.Form("p_host") & "")
    prepPort = PrepVal(Request.Form("p_port") & "")
    prepDb = PrepVal(Request.Form("p_db") & "")
    prepUser = PrepVal(Request.Form("p_user") & "")
    If prepRoot = "" Then prepRoot = "D:\Migrate"
    If prepMdb = "" Then prepMdb = prepRoot & "\g3.mdb"
    If prepHost = "" Then prepHost = "127.0.0.1"
    If prepPort = "" Then prepPort = "3306"
    If prepUser = "" Then prepUser = "root"
    If prepDb = "" Then
        prepErr = "数据库名不能为空——就是本站正在使用的库名（例如 gjxt）"
    ElseIf Not IsNumeric(prepPort) Then
        prepErr = "端口必须是数字"
    Else
        prepQs = "cfg=1&root=" & Server.URLEncode(prepRoot) & "&mdb=" & Server.URLEncode(prepMdb) & _
                 "&host=" & Server.URLEncode(prepHost) & "&port=" & Server.URLEncode(prepPort) & _
                 "&db=" & Server.URLEncode(prepDb) & "&user=" & Server.URLEncode(prepUser)
        prepDone = True
    End If
End If
If act = "tcheck" Then prepTick = True

' —— 五、新媒用稿标记（按【新媒用稿】标题标签回填 type，幂等） ——
' 自 fix_doctype.asp 并入迁移体检：管理员处理迁移数据时无需再跳转独立页面。
' DocTitle 含【新媒用稿】→ type=1（新媒），否则 type=0（标准）；
' 单条 UPDATE 全量回填，可重复执行。注意：无标记的手工指定 type 会被覆盖为
' 标准——执行前请确认该口径符合当前数据处理阶段
Dim mkDone, mkTotal, mkTag, mkType1, mkType0, mkSampleHtml, mkRow, mkT, mkIsNew, mkTypeText
mkDone = False
If act = "docmark" And Request.QueryString("go") = "1" Then
    W "UPDATE doc SET type=IF(DocTitle LIKE '%【新媒用稿】%',1,0)"
    mkDone = True
End If

' —— 三、doc_old 旧库稿件迁移 ——
Dim stDocOld, stOldMap
Dim oldTotal, oldMigrated, oldPending, oldPendOk, oldPendBad
Dim oldSampleHtml, oldFixCnt, oldFixHtml, oldBatchCap
Dim oldGo, oldErrs, oldErrCnt, oldMigCnt, oldRemain, oldIds, oldRow, oldSqlId
Dim nId, nTitle, nContent, nDocData, nGjdata, nRep, nModder, nModtime, nStatus, nType
Dim nRepRaw, nModderRaw, oldPart, oldParts, jErrs, rOld, rk, tCut
oldBatchCap = 200

' 数值安全转换：NULL/空串回退 0，杜绝 CLng("") 抛 Type Mismatch（与 fix_doctype 一致）
Function ValLng(ByVal v)
    If IsArray(v) Then
        ValLng = 0
        Exit Function
    End If
    v = Trim(v & "")
    ' 块状分支（引擎单行 If/Then/Else 双分支有块栈损坏缺陷，全站禁用）
    If IsNumeric(v) Then
        ValLng = CLng(v)
    Else
        ValLng = 0
    End If
End Function

' SQL 字面量安全化（与 savedoc/tags 同口径：\ 与 ' 均加倍后包引号）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    t = Replace(t, Chr(0), "")
    SqlStr = "'" & t & "'"
End Function

' 【G3DB 迁移】只读查询（结构探测/数据体检/清单渲染/JSON 统计）统一经 Q()：
' G3DB 优先，失败回退 ADODB，SQL 文本两路完全一致。
' 【写入分工】本页全部写库动作（ALTER 结构增补、convert 原子 INSERT...SELECT
' 转换、assign 批量指定、oldmig 逐行迁入）保留 ADODB——g3.Exec 失败静默
' （2026-09-24 探针实证：主键冲突/坏 SQL 均 err=0 且不落库），本页写路径
' 全部依赖 On Error Resume Next + Err.Number 报告成败，静默失败会虚报成功；
' 且 DDL 归 ADODB 本就是迁移既定原则。这些是管理员冷路径，读多写少，
' 读端 G3DB 化已覆盖页面的每请求开销
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then Set r = conn.Execute(sql)
    Set Q = r
End Function

' 【CONN_MODE Stage B1d/B2】双路执行 W 与结构增补 EnsureColG3 现由
' docplain.asp 提供（本页包含 docplain——避免重定义）


' 结构增补（DDL）：g3.Exec + HasCol 回查确认，未确认回退 ADODB 原语句
' （ADODB 在 OERN 下正确抛 Err，保持既有 createdList/convErr 报告语义）


' 稿件最小可用 ID 分配（idalloc.asp 同口径的页面自足精简版——迁移动作仅本页
' 使用，不为单一调用引入运行时包含；填洞优先，无洞回退 MAX+1）。
' 【CONN_MODE off】双路：G3DB 优先（失败静默返回 0，INSERT id=0 触发自增
' 兜底，与 NextFreeIdG3 同语义），不可用时回退传入的 ADODB 连接
Function NextDocId(ByVal cn)
    Dim rr, sql
    sql = "SELECT COALESCE((SELECT MIN(g.gap) FROM (" & _
        "SELECT a.id + 1 AS gap FROM doc a LEFT JOIN doc b ON b.id = a.id + 1 WHERE b.id IS NULL" & _
        " UNION ALL SELECT 1 AS gap FROM (SELECT 1 AS one) x WHERE NOT EXISTS (SELECT 1 FROM doc WHERE id = 1)" & _
        ") g)," & _
        " (SELECT COALESCE(MAX(id), 0) + 1 FROM doc)) AS freeId"
    If g3Ready Then
        Set rr = g3.Query(sql)
        If IsEmpty(rr) Then
            NextDocId = 0
            Exit Function
        End If
        If rr.EOF Then
            rr.Close
            Set rr = Nothing
            NextDocId = 0
            Exit Function
        End If
    Else
        Set rr = cn.Execute(sql)
    End If
    NextDocId = ValLng(rr("freeId") & "")
    rr.Close
    Set rr = Nothing
End Function

' 结构探测（表/列名为本页代码常量）：COUNT(*) 形式，驱动下返回可靠数值
Function HasCol(ByVal tbl, ByVal col)
    Dim r
    HasCol = False
    Set r = Q("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                         " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" & tbl & "'" & _
                         " AND COLUMN_NAME = '" & col & "'")
    HasCol = (ValLng(r("cnt") & "") > 0)
    r.Close
    Set r = Nothing
End Function

Function HasTbl(ByVal tbl)
    Dim r
    HasTbl = False
    Set r = Q("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
                         " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" & tbl & "'")
    HasTbl = (ValLng(r("cnt") & "") > 0)
    r.Close
    Set r = Nothing
End Function

' ================= 结构体检（页面级状态，ProbeStruct 填充） =================
Dim stDocPlain, stRepTbl, stStatus, stType, stModder, stModtime, stTags, stDocTags, structErr
Dim stStatusGrpOk, stStatusGrpMiss
Dim stSqQ, stSqA, stSqOk

Sub ProbeStruct()
    structErr = ""
    On Error Resume Next
    stDocPlain = HasCol("doc", "DocPlain")
    stRepTbl   = HasTbl("doc_reporters")
    stStatus   = HasCol("doc", "status")
    stType     = HasCol("doc", "type")
    stModder   = HasCol("doc", "modder")
    stModtime  = HasCol("doc", "modtime")
    stTags     = HasTbl("tags")
    stDocTags  = HasTbl("doc_tags")
    stSqQ      = HasCol("oauser", "sec_q")
    stSqA      = HasCol("oauser", "sec_a")
    If Err.Number <> 0 Then
        structErr = Err.Description
        Err.Clear
    End If
    On Error GoTo 0
    ' 审稿/类型字段组：仅当全部就绪才视为可用（缺失项逐个列出）
    stStatusGrpMiss = ""
    If Not stStatus Then stStatusGrpMiss = stStatusGrpMiss & "status "
    If Not stType Then stStatusGrpMiss = stStatusGrpMiss & "type "
    If Not stModder Then stStatusGrpMiss = stStatusGrpMiss & "modder "
    If Not stModtime Then stStatusGrpMiss = stStatusGrpMiss & "modtime "
    stStatusGrpOk = (stStatusGrpMiss = "")
    ' 密保字段组（自助注册找回密码）
    stSqOk = (stSqQ And stSqA)
End Sub

' ================= 数据体检（页面级状态，ProbeData 填充） =================
' repReady：doc_reporters 表就绪（未就绪时绑定类体检跳过并提示）
Dim repReady, dataErr
Dim dTotal, dRepOk, dRepBad, dRepHeal, dBindRows, dBindMissing, dBindOrphan

Sub ProbeData()
    dataErr = ""
    dTotal = 0
    dRepOk = 0
    dRepBad = 0
    dRepHeal = 0
    dBindRows = 0
    dBindMissing = 0
    dBindOrphan = 0
    repReady = HasTbl("doc_reporters")
    On Error Resume Next
    Dim r
    Set r = Q("SELECT COUNT(*) AS cnt FROM doc")
    dTotal = ValLng(r("cnt") & "")
    r.Close
    Set r = Nothing
    ' 主记者有效 / 缺失或悬空（NULL、0、指向已删除用户）
    Set r = Q("SELECT COUNT(*) AS cnt FROM doc d WHERE d.Reporter IS NOT NULL AND d.Reporter <> 0" & _
                         " AND EXISTS (SELECT 1 FROM oauser u WHERE u.id = d.Reporter)")
    dRepOk = ValLng(r("cnt") & "")
    r.Close
    Set r = Nothing
    dRepBad = dTotal - dRepOk
    If repReady Then
        ' 绑定行总数 / 悬空绑定（指向不存在稿件或用户）
        Set r = Q("SELECT COUNT(*) AS cnt FROM doc_reporters")
        dBindRows = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        Set r = Q("SELECT COUNT(*) AS cnt FROM doc_reporters dr" & _
                             " WHERE NOT EXISTS (SELECT 1 FROM doc d WHERE d.id = dr.doc_id)" & _
                             " OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id = dr.user_id)")
        dBindOrphan = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        ' 主记者有效但绑定表缺该行的稿件（转换将补绑定）
        Set r = Q("SELECT COUNT(*) AS cnt FROM doc d" & _
                             " INNER JOIN oauser u ON u.id = d.Reporter" & _
                             " WHERE d.Reporter > 0" & _
                             " AND NOT EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id = d.Reporter)")
        dBindMissing = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        ' 主记者缺失/悬空且存在绑定的稿件（转换可自愈回填首记者）
        Set r = Q("SELECT COUNT(*) AS cnt FROM doc d" & _
                             " WHERE (d.Reporter IS NULL OR d.Reporter = 0" & _
                             "        OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id = d.Reporter))" & _
                             " AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id = d.id)")
        dRepHeal = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
    End If
    If Err.Number <> 0 Then
        dataErr = Err.Description
        Err.Clear
    End If
    On Error GoTo 0
End Sub

' IIf 兼容函数（VBScript 无内置 IIf；仅本页内部使用）
Function IIf(ByVal cond, ByVal a, ByVal b)
    ' 块状分支（引擎单行 If/Then/Else 双分支有块栈损坏缺陷，全站禁用）
    If cond Then
        IIf = a
    Else
        IIf = b
    End If
End Function

' 转换量展示：-1 表示因前置结构未就绪而跳过
Function ConvTxt(ByVal n, ByVal unit)
    If n < 0 Then
        ConvTxt = "<span class=""has-text-grey"">跳过（前置结构未就绪）</span>"
    Else
        ConvTxt = "<strong>" & n & "</strong> " & unit
    End If
End Function

' ================= 执行转换（act=convert） =================
Dim createdList, convOrphan, convBind, convHeal, convRe, convReBind, convErr, convDone, stillWarn
createdList = ""
convOrphan = -1        ' -1 = 未执行（表未就绪等原因跳过）
convBind = -1
convHeal = -1
convRe = -1
convReBind = -1
convErr = ""
convDone = (act = "convert")
stillWarn = ""

If convDone Then
    On Error Resume Next

    ' —— 一、结构增补 ——
    ' DocPlain 生成列 + doc_reporters 表 + 旧 doc.score 数据迁移 + NULL Reporter 兜底：
    ' 公共自适应层承担（无条件重探测，同时刷新 Session 结构缓存，本会话立即生效）
    Dim hadPlain, hadRepTbl
    hadPlain = HasCol("doc", "DocPlain")
    hadRepTbl = HasTbl("doc_reporters")
    If Err.Number <> 0 Then Err.Clear
    EnsureDocColumns
    If Err.Number = 0 Then
        ' 自适应层补建的结构纳入增补清单（与下方 ALTER 列同口径报告）
        If (Not hadPlain) And HasCol("doc", "DocPlain") Then createdList = createdList & "DocPlain生成列|"
        If (Not hadRepTbl) And HasTbl("doc_reporters") Then createdList = createdList & "doc_reporters表|"
    Else
        convErr = "结构自适应层：" & Err.Description
        Err.Clear
    End If

    ' doc 审稿/类型字段：缺失才 ALTER，补列后空值规范化（幂等：已有列不触碰）
    If Not HasCol("doc", "status") Then
        EnsureColG3 "doc", "status", "ALTER TABLE doc ADD COLUMN status bigint NULL", createdList
        If HasCol("doc", "status") Then
            W "UPDATE doc SET status = 0 WHERE status IS NULL"   ' 规范化为「未审」
            If Err.Number <> 0 Then Err.Clear
        End If
    End If
    If Not HasCol("doc", "type") Then
        EnsureColG3 "doc", "type", "ALTER TABLE doc ADD COLUMN type bigint NULL", createdList
        If HasCol("doc", "type") Then
            W "UPDATE doc SET type = 0 WHERE type IS NULL"       ' 规范化为「标准」
            If Err.Number <> 0 Then Err.Clear
        End If
    End If
    If Not HasCol("doc", "modder") Then
        EnsureColG3 "doc", "modder", "ALTER TABLE doc ADD COLUMN modder int NULL", createdList
    End If
    If Not HasCol("doc", "modtime") Then
        EnsureColG3 "doc", "modtime", "ALTER TABLE doc ADD COLUMN modtime datetime NULL", createdList
    End If

    ' oauser 密保字段（记者自助注册 + 登录页密保找回）：缺失才 ALTER。
    ' 【列名迁移】中文列已统一改英文（密保问题→sec_q、密保答案→sec_a），
    ' 本自适应仅在全新库（两列皆缺）时补建新名——旧中文列的存在不代表
    ' sec_q 已就绪，旧库请先执行列改名再运行体检
    If Not HasCol("oauser", "sec_q") Then
        EnsureColG3 "oauser", "sec_q", "ALTER TABLE oauser ADD COLUMN sec_q varchar(100) NULL", createdList
    End If
    If Not HasCol("oauser", "sec_a") Then
        EnsureColG3 "oauser", "sec_a", "ALTER TABLE oauser ADD COLUMN sec_a varchar(225) NULL", createdList
    End If

    ' —— 二、数据转换（doc_reporters 就绪时执行；顺序：清悬空 → 补绑定 → 自愈） ——
    If HasTbl("doc_reporters") Then
        ' 1. 悬空绑定清理（执行前后计数取差值报告；子查询均为他表，删除合法）
        ProbeData
        Dim orphanBefore
        orphanBefore = dBindOrphan
        W "DELETE FROM doc_reporters" & _
         " WHERE doc_id NOT IN (SELECT id FROM doc)" & _
         " OR user_id NOT IN (SELECT id FROM oauser)"
        If Err.Number = 0 Then
            ProbeData
            convOrphan = orphanBefore - dBindOrphan
            If convOrphan < 0 Then convOrphan = 0
        Else
            Err.Clear
        End If

        ' 2. 主记者绑定补全：Reporter 有效且绑定缺行 → 原子补行（NOT EXISTS 防重，幂等）
        ProbeData
        Dim missingBefore
        missingBefore = dBindMissing
        W "INSERT INTO doc_reporters (doc_id, user_id)" & _
         " SELECT d.id, d.Reporter FROM doc d" & _
         " INNER JOIN oauser u ON u.id = d.Reporter" & _
         " WHERE d.Reporter > 0" & _
         " AND NOT EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id = d.Reporter)"
        If Err.Number = 0 Then
            ProbeData
            convBind = missingBefore - dBindMissing
            If convBind < 0 Then convBind = 0
        Else
            Err.Clear
        End If

        ' 3. 主记者自愈：NULL/0/悬空且有绑定 → 回填首记者（MIN(user_id)），
        '    绝不覆盖有效主记者（与 savedoc 保存时自愈口径一致，另覆盖悬空形态）
        ProbeData
        Dim healBefore
        healBefore = dRepHeal
        W "UPDATE doc d" & _
         " SET d.Reporter = (SELECT MIN(dr.user_id) FROM doc_reporters dr WHERE dr.doc_id = d.id)" & _
         " WHERE (d.Reporter IS NULL OR d.Reporter = 0" & _
         "        OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id = d.Reporter))" & _
         " AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id = d.id)"
        If Err.Number = 0 Then
            ProbeData
            convHeal = healBefore - dRepHeal
            If convHeal < 0 Then convHeal = 0
        Else
            Err.Clear
        End If

        ' 4. 主记者按旧库ID回挂：台账 doc_old_map 留档的 old_reporter 如今在
        '    oauser 中已存在（覆盖「管理员按旧系统用户ID重建用户」的对号场景，
        '    含直接导入旧用户表的情形）且稿件仍无主 → 回挂 Reporter 并补绑定。
        '    绝不触碰已有有效主记者的稿件；仅对空/0 生效，幂等可重复
        If HasTbl("doc_old_map") Then
            Dim reBefore, reBindBefore
            ProbeData
            reBefore = dRepBad
            reBindBefore = dBindMissing
            W "UPDATE doc d INNER JOIN doc_old_map m ON m.doc_id = d.id" & _
             " SET d.Reporter = m.old_reporter" & _
             " WHERE (d.Reporter IS NULL OR d.Reporter = 0)" & _
             " AND m.old_reporter > 0" & _
             " AND EXISTS (SELECT 1 FROM oauser u WHERE u.id = m.old_reporter)"
            If Err.Number = 0 Then
                W "INSERT INTO doc_reporters (doc_id, user_id)" & _
                 " SELECT d.id, d.Reporter FROM doc d" & _
                 " INNER JOIN doc_old_map m ON m.doc_id = d.id" & _
                 " WHERE d.Reporter > 0" & _
                 " AND NOT EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id = d.Reporter)"
            End If
            If Err.Number = 0 Then
                ProbeData
                convRe = reBefore - dRepBad
                If convRe < 0 Then convRe = 0
                convReBind = reBindBefore - dBindMissing
                If convReBind < 0 Then convReBind = 0
            Else
                Err.Clear
            End If
        End If
    End If

    If Err.Number <> 0 Then
        convErr = convErr & IIf(convErr <> "", "；", "") & Err.Description
        Err.Clear
    End If
    On Error GoTo 0
End If

' ================= 无主稿件批量指定（act=assign，JSON 接口） =================
' 表单：docs = 无主稿件ID CSV；users = 记者ID CSV（勾选顺序，首位为主记者）。
' 安全口径：逐值整数化 + 去重 + 用户存在性校验；仅更新 Reporter 为空/0 的稿件
' （绝不触碰已有主记者的数据）；绑定以 NOT EXISTS 原子补行防重；
' 单批稿件上限 500。执行前后计数差即实际生效量。
If act = "assign" Then
    Dim aDocs, aUsers, aRsA, aOkDocs, aOkUsers, aTmpA, aIA, aVA, aMain, aDup
    Dim aCntBefore, aCntAfter, aBindBefore, aBindAfter, aMsg, aU2
    aOkDocs = ""
    aOkUsers = ""
    aMain = 0
    aMsg = ""
    aDup = ","
    aDocs = Split(Trim(Request.Form("docs") & ""), ",")
    For aIA = 0 To UBound(aDocs)
        aVA = Trim(aDocs(aIA) & "")
        If aVA <> "" And IsNumeric(aVA) Then
            aVA = CStr(CLng(aVA))
            If CLng(aVA) > 0 And InStr(aDup, "," & aVA & ",") = 0 Then
                aDup = aDup & aVA & ","
                aOkDocs = aOkDocs & IIf(aOkDocs = "", "", ",") & aVA
            End If
        End If
    Next
    If UBound(Split(aOkDocs & ",", ",")) > 500 Then aMsg = "单批最多指定 500 篇，请分批执行"
    aDup = ","
    aUsers = Split(Trim(Request.Form("users") & ""), ",")
    For aIA = 0 To UBound(aUsers)
        aVA = Trim(aUsers(aIA) & "")
        If aVA <> "" And IsNumeric(aVA) Then
            aVA = CStr(CLng(aVA))
            If CLng(aVA) > 0 And InStr(aDup, "," & aVA & ",") = 0 Then
                aDup = aDup & aVA & ","
                aOkUsers = aOkUsers & IIf(aOkUsers = "", "", ",") & aVA
            End If
        End If
    Next
    If aMsg = "" And aOkUsers <> "" Then
        ' 逐一校验用户存在（悬空用户ID 拒绝整批，防误挂）
        For Each aU2 In Split(aOkUsers, ",")
            Set aRsA = Q("SELECT COUNT(*) AS cnt FROM oauser WHERE ID = " & CLng(aU2))
            If ValLng(aRsA("cnt") & "") = 0 Then
                aMsg = "记者ID " & aU2 & " 在用户表中不存在，请刷新页面后重选"
            End If
            aRsA.Close
            If aMsg <> "" Then Exit For
        Next
        If aMsg = "" Then aMain = CLng(Split(aOkUsers, ",")(0))
    End If
    If aMsg = "" And (aOkDocs = "" Or aOkUsers = "") Then aMsg = "未提供有效的稿件或记者清单"
    If aMsg = "" Then
        Set aRsA = Q("SELECT COUNT(*) AS cnt FROM doc WHERE id IN (" & aOkDocs & ") AND (Reporter IS NULL OR Reporter = 0)")
        aCntBefore = ValLng(aRsA("cnt") & "")
        aRsA.Close
        Set aRsA = Nothing
        Set aRsA = Q("SELECT COUNT(*) AS cnt FROM doc_reporters WHERE doc_id IN (" & aOkDocs & ")")
        aBindBefore = ValLng(aRsA("cnt") & "")
        aRsA.Close
        Set aRsA = Nothing
        W "UPDATE doc SET Reporter = " & aMain & " WHERE id IN (" & aOkDocs & ") AND (Reporter IS NULL OR Reporter = 0)"
        If Err.Number = 0 Then
            ' 全部勾选用户（含主记者）逐个补建绑定：NOT EXISTS 防重，幂等
            For Each aU2 In Split(aOkUsers, ",")
                W "INSERT INTO doc_reporters (doc_id, user_id)" & _
                 " SELECT d.id, " & CLng(aU2) & " FROM doc d" & _
                 " WHERE d.id IN (" & aOkDocs & ") AND d.Reporter = " & aMain & _
                 " AND NOT EXISTS (SELECT 1 FROM doc_reporters x WHERE x.doc_id = d.id AND x.user_id = " & CLng(aU2) & ")"
                If Err.Number <> 0 Then Exit For
            Next
        End If
        If Err.Number = 0 Then
            Set aRsA = Q("SELECT COUNT(*) AS cnt FROM doc WHERE id IN (" & aOkDocs & ") AND (Reporter IS NULL OR Reporter = 0)")
            aCntAfter = ValLng(aRsA("cnt") & "")
            aRsA.Close
            Set aRsA = Nothing
            Set aRsA = Q("SELECT COUNT(*) AS cnt FROM doc_reporters WHERE doc_id IN (" & aOkDocs & ")")
            aBindAfter = ValLng(aRsA("cnt") & "")
            aRsA.Close
            Set aRsA = Nothing
        End If
        If Err.Number <> 0 Then
            aMsg = "执行失败：" & Err.Description
            Err.Clear
        End If
    End If
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    ' 【原生库迁移 G3JSON】Stringify 优先（完整转义换行/控制字符——原 Replace
    ' 仅处理反斜杠与引号，错误描述含换行即产出非法 JSON），不可用回退手拼
    Dim jD, jOut
    Set jD = Crt("Scripting.Dictionary")
    If aMsg <> "" Then
        jD.Add "ok", False
        jD.Add "msg", aMsg
    Else
        jD.Add "ok", True
        jD.Add "assigned", CLng(aCntBefore - aCntAfter)
        jD.Add "bound", CLng(aBindAfter - aBindBefore)
    End If
    jOut = JsonOut(jD)
    If jOut <> "" Then
        Response.Write jOut
    Else
        If aMsg <> "" Then
            Response.Write "{""ok"":false,""msg"":""" & Replace(Replace(aMsg, "\", "\\"), """", "\""") & """}"
        Else
            Response.Write "{""ok"":true,""assigned"":" & (aCntBefore - aCntAfter) & ",""bound"":" & (aBindAfter - aBindBefore) & "}"
        End If
    End If
    Response.End
End If

' ================= 三、doc_old 旧库稿件迁移（act=oldmig，JSON 批量接口） =================
' 数据安全约定：doc_old 永不改动（只读源表）；对应关系记录于台账 doc_old_map，
' 幂等依据 NOT EXISTS(map)；单批上限 oldBatchCap 行，浏览器端循环调用直至完成；
' 失败逐行报告且不中断其余行（部分成功可安全续跑）。乱序风险由 old_id 主键
' 与 doc_id 唯一键双重防重兜底。
Function UserIdExists(ByVal uid)
    Dim rr
    UserIdExists = False
    If uid <= 0 Then Exit Function
    Set rr = Q("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & uid)
    UserIdExists = (ValLng(rr("cnt") & "") > 0)
    rr.Close
    Set rr = Nothing
End Function

Function JsonEsc(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, """", "\""")
    t = Replace(t, vbCr, " ")
    t = Replace(t, vbLf, " ")
    JsonEsc = """" & t & """"
End Function

If act = "oldmig" Then
    Response.ContentType = "application/json"
    Response.Charset = "utf-8"
    oldGo = Request.Form("go") & ""
    If oldGo <> "1" Or Not HasTbl("doc_old") Then
        conn.Close
        Set conn = Nothing
        Response.Write "{""ok"":false,""msg"":""请求无效或 doc_old 表不存在""}"
        Response.End
    End If
    On Error Resume Next
    oldErrs = ""
    oldErrCnt = 0
    oldMigCnt = 0
    oldRemain = 0
    ' 台账表：old_id 主键（一行只迁一次）+ doc_id 唯一（新稿不重复挂账）+ old_reporter 留档备查
    W "CREATE TABLE IF NOT EXISTS doc_old_map (" & _
      "old_id int NOT NULL," & _
      "doc_id int NOT NULL," & _
      "old_reporter int NULL," & _
      "migrated_at datetime NOT NULL," & _
      "PRIMARY KEY (old_id)," & _
      "UNIQUE KEY uq_oldmap_doc (doc_id)" & _
      ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ' g3.Exec 失败静默（探针实证）——以 HasTbl 回查确认，未确认视为创建失败
    If Not HasTbl("doc_old_map") Then
        oldErrs = "创建台账表 doc_old_map 失败（或确认失败）"
        oldErrCnt = 1
        Err.Clear
    End If

    If oldErrCnt = 0 Then
        ' doc_old 列结构自适应：老表可能缺少 gjdata/modder/modtime/status/type
        ' （真实承接表曾缺 type 导致整批静默失败），缺失列按安全默认值处理：
        ' type→0（标准）、status→0（未审）、modder/modtime/gjdata→NULL
        Dim oldHasGj, oldHasMod, oldHasMt, oldHasStatus, oldHasType, oldCols
        oldHasGj = HasCol("doc_old", "gjdata")
        oldHasMod = HasCol("doc_old", "modder")
        oldHasMt = HasCol("doc_old", "modtime")
        oldHasStatus = HasCol("doc_old", "status")
        oldHasType = HasCol("doc_old", "type")
        ' 【时区适配】日期列 DATE_FORMAT 字符串化：引擎非 UTC 时区时 ADODB 读
        ' DATETIME 按 UTC 解释转本地（+8h），FmtDbDateTime 会把偏移值写库——
        ' ISO 字符串直达零偏移，下方 FmtDbDateTime 对 ISO 字符串解析正确
        oldCols = "DocTitle, DocContent, DATE_FORMAT(DocData, '%Y-%m-%d %H:%i:%s') AS DocData, Reporter"
        If oldHasGj Then oldCols = oldCols & ", DATE_FORMAT(gjdata, '%Y-%m-%d %H:%i:%s') AS gjdata"
        If oldHasMod Then oldCols = oldCols & ", modder"
        If oldHasMt Then oldCols = oldCols & ", DATE_FORMAT(modtime, '%Y-%m-%d %H:%i:%s') AS modtime"
        If oldHasStatus Then oldCols = oldCols & ", status"
        If oldHasType Then oldCols = oldCols & ", type"

        ' 阶段一：锁定本批待迁移 old_id（游标即取即关，写库前不持有 SELECT）
        oldIds = "|"
        Set oldRow = Q("SELECT o.id FROM doc_old o" & _
                                  " WHERE NOT EXISTS (SELECT 1 FROM doc_old_map m WHERE m.old_id = o.id)" & _
                                  " ORDER BY o.id ASC LIMIT " & oldBatchCap)
        Do While Not oldRow.EOF
            oldIds = oldIds & ValLng(oldRow("id") & "") & "|"
            oldRow.MoveNext
        Loop
        oldRow.Close
        Set oldRow = Nothing
        ' 阶段二：逐行取数 → 迁入 doc（按列名读取；正文 verbatim 经 SqlStr 转义）
        oldParts = Split(oldIds, "|")
        For Each oldPart In oldParts
            If oldPart <> "" Then
                oldSqlId = -1
                oldSqlId = ValLng(oldPart)
                Set oldRow = Q("SELECT " & oldCols & " FROM doc_old WHERE id=" & oldSqlId)
                If oldRow.EOF Then
                    oldRow.Close
                    Set oldRow = Nothing
                Else
                    nTitle = oldRow("DocTitle") & ""
                    nContent = oldRow("DocContent") & ""
                    ' 【引擎规避 2.3.22】DATETIME 列返回 Date 变体，&"" 字符串化
                    ' 为美式 12 小时制（MariaDB 拒绝 AM 后缀），经 FmtDbDateTime
                    ' 显式产出 yyyy-mm-dd HH:mm:ss 字面量
                    nDocData = IIf(FmtDbDateTime(oldRow("DocData")) <> "", SqlStr(FmtDbDateTime(oldRow("DocData"))), "NULL")
                    nGjdata = "NULL"
                    If oldHasGj Then nGjdata = IIf(FmtDbDateTime(oldRow("gjdata")) <> "", SqlStr(FmtDbDateTime(oldRow("gjdata"))), "NULL")
                    ' 记者/审稿人：仅当指向本系统现存用户才回挂，否则 NULL（导入后人工指定）
                    nRepRaw = ValLng(oldRow("Reporter") & "")
                    nRep = "NULL"
                    If nRepRaw > 0 Then
                        If UserIdExists(nRepRaw) Then nRep = CStr(nRepRaw)
                    End If
                    nModder = "NULL"
                    If oldHasMod Then
                        nModderRaw = ValLng(oldRow("modder") & "")
                        If nModderRaw > 0 Then
                            If UserIdExists(nModderRaw) Then nModder = CStr(nModderRaw)
                        End If
                    End If
                    nModtime = "NULL"
                    If oldHasMt Then nModtime = IIf(FmtDbDateTime(oldRow("modtime")) <> "", SqlStr(FmtDbDateTime(oldRow("modtime"))), "NULL")
                    nStatus = 0
                    If oldHasStatus Then
                        nStatus = ValLng(oldRow("status") & "")
                        If nStatus < 0 Or nStatus > 2 Then nStatus = 0
                    End If
                    nType = 0
                    If oldHasType Then
                        nType = ValLng(oldRow("type") & "")
                        If nType <> 0 And nType <> 1 Then nType = 0
                    End If
                    oldRow.Close
                    Set oldRow = Nothing

                    nId = NextDocId(conn)
                    Dim insSql, insOk, rsV
                    insSql = "INSERT INTO doc (id, DocTitle, DocContent, Docdata, gjdata, Reporter, modder, modtime, status, type)" & _
                             " VALUES (" & nId & ", " & SqlStr(nTitle) & ", " & SqlStr(nContent) & ", " & nDocData & ", " & nGjdata & ", " & nRep & ", " & nModder & ", " & nModtime & ", " & nStatus & ", " & nType & ")"
                    insOk = False
                    If g3Ready Then
                        g3.Exec insSql
                        Set rsV = g3.Query("SELECT COUNT(*) AS cnt FROM doc WHERE id=?", nId)
                        If Not IsEmpty(rsV) Then
                            If Not rsV.EOF Then insOk = (ValLng(rsV("cnt") & "") = 1)
                            rsV.Close
                            Set rsV = Nothing
                        End If
                        If Not insOk Then conn.Execute insSql   ' 未确认→ADODB 回退（OERN 下 Err 可判）
                    Else
                        conn.Execute insSql
                    End If
                    If Err.Number <> 0 Then
                        oldErrCnt = oldErrCnt + 1
                        If oldErrCnt <= 5 Then oldErrs = oldErrs & "doc_old #" & oldSqlId & " 写入稿件库失败：" & Err.Description & "|"
                        Err.Clear
                    Else
                        ' 有效主记者补绑定（失败不致命：由「主记者绑定补全」转换自愈）
                        If nRep <> "NULL" Then
                            W "INSERT INTO doc_reporters (doc_id, user_id) VALUES (" & nId & ", " & nRep & ")" & _
                              " ON DUPLICATE KEY UPDATE user_id = user_id"
                            If Err.Number <> 0 Then Err.Clear
                        End If
                        ' 台账记账（幂等依据；失败必须显式暴露——否则重复执行会二次迁移）
                        Dim ledOk, rsLed
                        ledOk = False
                        If g3Ready Then
                            g3.Exec "INSERT INTO doc_old_map (old_id, doc_id, old_reporter, migrated_at)" & _
                                    " VALUES (" & oldSqlId & ", " & nId & ", " & IIf(nRepRaw > 0, CStr(nRepRaw), "NULL") & ", Now())"
                            Set rsLed = g3.Query("SELECT COUNT(*) AS cnt FROM doc_old_map WHERE old_id=?", oldSqlId)
                            If Not IsEmpty(rsLed) Then
                                If Not rsLed.EOF Then ledOk = (ValLng(rsLed("cnt") & "") = 1)
                                rsLed.Close
                                Set rsLed = Nothing
                            End If
                            If Not ledOk Then conn.Execute "INSERT INTO doc_old_map (old_id, doc_id, old_reporter, migrated_at)" & _
                                         " VALUES (" & oldSqlId & ", " & nId & ", " & IIf(nRepRaw > 0, CStr(nRepRaw), "NULL") & ", Now())"
                        Else
                            conn.Execute "INSERT INTO doc_old_map (old_id, doc_id, old_reporter, migrated_at)" & _
                                         " VALUES (" & oldSqlId & ", " & nId & ", " & IIf(nRepRaw > 0, CStr(nRepRaw), "NULL") & ", Now())"
                        End If
                        If Err.Number <> 0 Then
                            oldErrCnt = oldErrCnt + 1
                            If oldErrCnt <= 5 Then oldErrs = oldErrs & "doc_old #" & oldSqlId & "（已入稿件库 id=" & nId & "）台账写入失败：" & Err.Description & "——请先人工核对再操作|"
                            Err.Clear
                        Else
                            oldMigCnt = oldMigCnt + 1
                        End If
                    End If
                End If
            End If
        Next
        ' 剩余统计
        Set oldRow = Q("SELECT COUNT(*) AS cnt FROM doc_old o WHERE NOT EXISTS (SELECT 1 FROM doc_old_map m WHERE m.old_id = o.id)")
        oldRemain = ValLng(oldRow("cnt") & "")
        oldRow.Close
        Set oldRow = Nothing
    End If
    On Error GoTo 0
    ' JSON 输出（错误最多回传 5 条）。【原生库迁移 G3JSON】Stringify 优先：
    ' Go 端转义完整覆盖换行/控制字符（JsonEsc 的 vbCr/Lf→空格替换为有损降级，
    ' 裸控制字符本会使 JSON.parse 拒解），不可用回退手拼路径。
    ' 【09-24 晚复核】errors 数组改经 JsonNewArr 构造（NewArray 零长度经
    ' Stringify 输出 []，消除 Split 零长度数组呈 [""] 的陷阱）——零错误
    ' 分支亦统一走 Stringify；注意 Stringify 按键名排序输出（与手拼的
    ' 插入序不同，JSON.parse 消费端无感）
    Dim jErrItems, jErrN
    jErrs = ""
    jErrN = 0
    jErrItems = JsonNewArr()
    If oldErrs <> "" Then
        oldParts = Split(oldErrs, "|")
        For Each oldPart In oldParts
            If oldPart <> "" Then
                jErrs = jErrs & IIf(jErrs <> "", ",", "") & JsonEsc(oldPart)
                If jErrN < 5 Then
                    ReDim Preserve jErrItems(jErrN)
                    jErrItems(jErrN) = oldPart
                    jErrN = jErrN + 1
                End If
            End If
        Next
    End If
    Set jD = Crt("Scripting.Dictionary")
    jD.Add "ok", True
    jD.Add "migrated", CLng(oldMigCnt)
    jD.Add "remaining", CLng(oldRemain)
    If IsArray(jErrItems) Then
        jD.Add "errors", jErrItems
    End If
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    jOut = JsonOut(jD)
    If jOut <> "" Then
        Response.Write jOut
    Else
        Response.Write "{""ok"":true,""migrated"":" & oldMigCnt & ",""remaining"":" & oldRemain & ",""errors"":[" & jErrs & "]}"
    End If
    Response.End
End If

' 体检（转换后重探测则反映最新状态）
ProbeStruct
ProbeData

' —— 三、doc_old 迁移统计（体检同源口径；doc_old 缺失时全部置零）——
stDocOld = HasTbl("doc_old")
stOldMap = HasTbl("doc_old_map")
oldTotal = 0
oldMigrated = 0
oldPending = 0
oldPendOk = 0
oldPendBad = 0
oldSampleHtml = ""
oldFixCnt = 0
oldFixHtml = ""
If stDocOld Then
    On Error Resume Next
    Set rOld = Q("SELECT COUNT(*) AS cnt FROM doc_old")
    oldTotal = ValLng(rOld("cnt") & "")
    rOld.Close
    Set rOld = Nothing
    If stOldMap Then
        Set rOld = Q("SELECT COUNT(*) AS cnt FROM doc_old_map")
        oldMigrated = ValLng(rOld("cnt") & "")
        rOld.Close
        Set rOld = Nothing
    End If
    oldPending = oldTotal - oldMigrated
    If oldPending < 0 Then oldPending = 0
    If oldPending > 0 Then
        ' 记者可回挂口径：Reporter 指向本系统现存用户
        Set rOld = Q("SELECT COUNT(*) AS cnt FROM doc_old o" & _
                                " WHERE NOT EXISTS (SELECT 1 FROM doc_old_map m WHERE m.old_id = o.id)" & _
                                " AND o.Reporter IS NOT NULL AND o.Reporter > 0" & _
                                " AND EXISTS (SELECT 1 FROM oauser u WHERE u.id = o.Reporter)")
        oldPendOk = ValLng(rOld("cnt") & "")
        rOld.Close
        Set rOld = Nothing
        oldPendBad = oldPending - oldPendOk
        ' 待迁移样例（最新 10 条；【时区适配】DocData 字符串化防读取 +8 偏移）
        Set rOld = Q("SELECT o.id, o.DocTitle, DATE_FORMAT(o.DocData, '%Y-%m-%d %H:%i:%s') AS DocData," & _
                                " CASE WHEN o.Reporter IS NULL THEN 'bad' WHEN o.Reporter = 0 THEN 'bad'" & _
                                " WHEN EXISTS (SELECT 1 FROM oauser u WHERE u.id = o.Reporter) THEN 'ok' ELSE 'bad' END AS repk" & _
                                " FROM doc_old o WHERE NOT EXISTS (SELECT 1 FROM doc_old_map m WHERE m.old_id = o.id)" & _
                                " ORDER BY o.id DESC LIMIT 10")
        Do While Not rOld.EOF
            rk = rOld("repk") & ""
            tCut = rOld("DocTitle") & ""
            If Len(tCut) > 24 Then tCut = Left(tCut, 24) & "…"
            oldSampleHtml = oldSampleHtml & "<tr><td>" & ValLng(rOld("id") & "") & "</td><td>" & _
                Server.HTMLEncode(tCut) & "</td><td>" & Server.HTMLEncode(rOld("DocData") & "") & "</td><td>" & _
                IIf(rk = "ok", "<span class=""tag is-success is-light"">可回挂</span>", "<span class=""tag is-warning is-light"">待指定</span>") & "</td></tr>"
            rOld.MoveNext
        Loop
        rOld.Close
        Set rOld = Nothing
    End If
    ' 已迁移稿件中主记者缺失/悬空清单（人工修正入口：编辑页改派浮层）
    If stOldMap Then
        Set rOld = Q("SELECT COUNT(*) AS cnt FROM doc_old_map m INNER JOIN doc d ON d.id = m.doc_id" & _
                                " WHERE d.Reporter IS NULL OR d.Reporter = 0 OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id = d.Reporter)")
        oldFixCnt = ValLng(rOld("cnt") & "")
        rOld.Close
        Set rOld = Nothing
        If oldFixCnt > 0 Then
            Set rOld = Q("SELECT m.doc_id, d.DocTitle, m.old_reporter FROM doc_old_map m INNER JOIN doc d ON d.id = m.doc_id" & _
                                    " WHERE d.Reporter IS NULL OR d.Reporter = 0 OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id = d.Reporter)" & _
                                    " ORDER BY m.doc_id DESC LIMIT 20")
            Do While Not rOld.EOF
                tCut = rOld("DocTitle") & ""
                If Len(tCut) > 24 Then tCut = Left(tCut, 24) & "…"
                oldFixHtml = oldFixHtml & "<tr><td><a class=""has-text-link"" href=""DocEdit.asp?id=" & ValLng(rOld("doc_id") & "") & """ target=""_blank"">" & _
                    ValLng(rOld("doc_id") & "") & "（编辑）</a></td><td>" & Server.HTMLEncode(tCut) & "</td><td>" & _
                    IIf(ValLng(rOld("old_reporter") & "") > 0, CStr(ValLng(rOld("old_reporter") & "")), "—") & "</td></tr>"
                rOld.MoveNext
            Loop
            rOld.Close
            Set rOld = Nothing
        End If
    End If
    If Err.Number <> 0 Then Err.Clear
    On Error GoTo 0
End If

' 转换后残留问题提示
If convDone Then
    If dRepBad > 0 Then
        stillWarn = "仍有 " & dRepBad & " 篇稿件主记者缺失/悬空：" & _
                    dRepHeal & " 篇存在绑定（可再次执行转换回填），" & _
                    (dRepBad - dRepHeal) & " 篇无任何绑定（旧用户已删除且未留绑定），" & _
                    "可在下方「四、无主稿件批量指定」中批量指定记者。"
    End If
    If structErr <> "" Then
        stillWarn = stillWarn & "结构探测异常：" & Server.HTMLEncode(structErr)
    End If
End If

' —— 四、无主稿件批量指定（实时清单 + 用户候选，HTML 渲染前完成） ——
Dim unassnCnt, unassnHtml, uaUserHtml, uaRsU, uaT4, uaCls4, unassnOver
unassnCnt = 0
unassnHtml = ""
uaUserHtml = ""
unassnOver = False
On Error Resume Next
Set uaRsU = Q("SELECT COUNT(*) AS cnt FROM doc WHERE Reporter IS NULL OR Reporter = 0")
If Err.Number = 0 Then
    unassnCnt = ValLng(uaRsU("cnt") & "")
    uaRsU.Close
    Set uaRsU = Nothing
    If unassnCnt > 0 Then
        Set uaRsU = Q("SELECT d.id, d.DocTitle, DATE_FORMAT(d.Docdata, '%Y-%m-%d %H:%i:%s') AS Docdata, m.old_reporter FROM doc d" & _
                                 " LEFT JOIN doc_old_map m ON m.doc_id = d.id" & _
                                 " WHERE d.Reporter IS NULL OR d.Reporter = 0 ORDER BY d.id LIMIT 500")
        Do While Not uaRsU.EOF
            uaT4 = uaRsU("DocTitle") & ""
            If Len(uaT4) > 30 Then uaT4 = Left(uaT4, 30) & "…"
            unassnHtml = unassnHtml & "<tr>" & _
                "<td><label class=""checkbox mb-0""><input type=""checkbox"" class=""ua-dcb"" value=""" & ValLng(uaRsU("id") & "") & """></label></td>" & _
                "<td class=""has-text-weight-semibold"">" & ValLng(uaRsU("id") & "") & "</td>" & _
                "<td>" & Server.HTMLEncode(uaT4) & "</td>" & _
                "<td>" & Server.HTMLEncode(uaRsU("Docdata") & "") & "</td>" & _
                "<td>" & IIf(ValLng(uaRsU("old_reporter") & "") > 0, "旧库ID " & ValLng(uaRsU("old_reporter") & ""), "<span class=""has-text-grey"">—</span>") & "</td>" & _
                "</tr>"
            uaRsU.MoveNext
        Loop
        uaRsU.Close
        Set uaRsU = Nothing
        If unassnCnt > 500 Then unassnOver = True
    End If
End If
If Err.Number = 0 Then
    Set uaRsU = Q("SELECT id, username, urole FROM oauser ORDER BY id")
    Do While Not uaRsU.EOF
        Select Case uaRsU("urole") & ""
            Case "管理员"
                uaCls4 = "is-danger is-light"
            Case "编辑"
                uaCls4 = "is-info is-light"
            Case Else
                uaCls4 = "is-success is-light"
        End Select
        uaUserHtml = uaUserHtml & "<label class=""ua-user-item"">" & _
            "<input type=""checkbox"" class=""ua-ucb"" value=""" & ValLng(uaRsU("id") & "") & """ data-name=""" & LCase(Server.HTMLEncode(uaRsU("username") & "")) & """>" & _
            "<span class=""ua-uname"">" & Server.HTMLEncode(uaRsU("username") & "") & "</span>" & _
            "<span class=""tag is-small " & uaCls4 & """>" & Server.HTMLEncode(uaRsU("urole") & "") & "</span>" & _
            "</label>"
        uaRsU.MoveNext
    Loop
    uaRsU.Close
    Set uaRsU = Nothing
End If
If Err.Number <> 0 Then Err.Clear
On Error GoTo 0

' —— 五、新媒用稿标记统计（docmark 执行后此处数字即最新状态） ——
mkTotal = 0
mkTag = 0
mkType1 = 0
mkType0 = 0
mkSampleHtml = ""
Set mkRow = Q("SELECT COUNT(*) AS cnt FROM doc")
mkTotal = ValLng(mkRow("cnt") & "")
mkRow.Close
Set mkRow = Q("SELECT COUNT(*) AS cnt FROM doc WHERE DocTitle LIKE '%【新媒用稿】%'")
mkTag = ValLng(mkRow("cnt") & "")
mkRow.Close
Set mkRow = Q("SELECT COUNT(*) AS cnt FROM doc WHERE type+0=1")
mkType1 = ValLng(mkRow("cnt") & "")
mkRow.Close
Set mkRow = Q("SELECT COUNT(*) AS cnt FROM doc WHERE type+0=0")
mkType0 = ValLng(mkRow("cnt") & "")
mkRow.Close
' 抽样清单：含标记稿件（最新 30 条），展示当前类型便于核对回填口径
Set mkRow = Q("SELECT id, DocTitle, type+0 AS typeNum FROM doc" & _
    " WHERE DocTitle LIKE '%【新媒用稿】%' ORDER BY id DESC LIMIT 30")
Do While Not mkRow.EOF
    mkIsNew = (ValLng(mkRow("typeNum") & "") = 1)
    If mkIsNew Then
        mkTypeText = "<span class=""tag is-success is-light"">新媒</span>"
    Else
        mkTypeText = "<span class=""tag is-light"">标准</span>"
    End If
    mkT = mkRow("DocTitle") & ""
    If Len(mkT) > 30 Then mkT = Left(mkT, 30) & "…"
    mkSampleHtml = mkSampleHtml & "<tr><td>" & ValLng(mkRow("id") & "") & "</td><td>" & _
        Server.HTMLEncode(mkT) & "</td><td>" & mkTypeText & "</td></tr>"
    mkRow.MoveNext
Loop
mkRow.Close
    Set mkRow = Nothing

    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    %>
    <!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 迁移数据体检" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <div class="page-head is-flex is-align-items-center mb-2">
      <h1 class="title is-4 mb-0">管理中心 · 迁移数据体检</h1>
      <a class="button is-small is-light ml-3" href="migrate_guide.asp"><span class="icon is-small"><i data-lucide="list-checks"></i></span><span>分步引导</span></a>
    </div>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">

    <p class="help mb-3">
      用于核对并补齐新版功能所需的数据库结构，并把历史数据规整为新版口径：自动识别缺失字段，
      智能增补、把单人记者数据转换为绑定表记录；若库中存在承接旧稿件的 doc_old 表，还可将其内容正式迁入稿件库。
      全部转换幂等（可重复执行），原子语句防重，不触碰既有有效数据。
    </p>

    <%If convDone And convErr = "" Then%>
    <div class="notification is-success is-light py-2">
      <p class="mb-1"><strong>转换已执行</strong>（可重复执行，重复运行为 0 变更）：</p>
      <ul class="mb-0" style="list-style:disc;padding-left:1.25rem;">
        <li>结构增补：<%If createdList = "" Then%>无缺失，全部就绪<%Else%>新建 <%=Server.HTMLEncode(Replace(createdList, "|", "、"))%><%End If%></li>
        <li>悬空绑定清理：<%Response.Write ConvTxt(convOrphan, "行")%></li>
        <li>主记者绑定补全：<%Response.Write ConvTxt(convBind, "行")%></li>
        <li>主记者自愈回填：<%Response.Write ConvTxt(convHeal, "篇")%></li>
        <li>主记者按台账回挂（doc_old 对号）：<%Response.Write ConvTxt(convRe, "篇")%><%If convRe >= 0 Then%>（补建绑定 <%Response.Write ConvTxt(convReBind, "行")%>）<%End If%></li>
      </ul>
    </div>
    <%End If%>
    <%If convErr <> "" Then%>
    <div class="notification is-danger is-light py-2">转换过程中出现错误（已完成的步骤不受影响）：<%=Server.HTMLEncode(convErr)%></div>
    <%End If%>
    <%If stillWarn <> "" Then%>
    <div class="notification is-warning is-light py-2"><%=stillWarn%></div>
    <%End If%>
    <%If mkDone Then%>
    <div class="notification is-success is-light py-2">新媒用稿标记已执行：标题含【新媒用稿】→ 新媒，否则 → 标准。可重复执行（幂等），「新媒标记」选项卡的统计即最新状态。</div>
    <%End If%>

    <% ' 迁移准备是否「全新」（doc_old 未建或无行）→ 决定默认落在哪个选项卡；
       ' 必须在选项卡渲染前算好，且**不能放进上面 If stDocOld Then 块内**
       ' （表不存在时那个块整段跳过，prepFresh 会永远是 Empty）%>
    <%prepFresh = (Not stDocOld) Or (oldTotal = 0)%>
    <% ' 六板块 Bulma 选项卡：服务端动作（如 docmark）经 data-init 指定初始卡，
       ' 前端切换写入 URL 锚点，自动刷新后凭 hash 回到原卡；
       ' 全新迁移的站点（doc_old 未建或无行）默认落在「迁移准备」引导页，
       ' 已导入过数据的站点仍默认落在「结构体检」，不打扰既有操作习惯 %>
    <div class="tabs is-boxed" id="migTabs"<%If prepFresh Then%> data-init="migP0"<%ElseIf mkDone Then%> data-init="migP5"<%End If%>>
      <ul>
        <li<%If prepFresh Then%> class="is-active"<%End If%> data-panel="migP0"><a><span class="icon is-small"><i data-lucide="package-check"></i></span><span>迁移准备</span></a></li>
        <li<%If Not prepFresh Then%> class="is-active"<%End If%> data-panel="migP1"><a><span class="icon is-small"><i data-lucide="stethoscope"></i></span><span>结构体检</span></a></li>
        <li data-panel="migP2"><a><span class="icon is-small"><i data-lucide="refresh-cw"></i></span><span>数据转换</span></a></li>
        <li data-panel="migP3"><a><span class="icon is-small"><i data-lucide="folder-input"></i></span><span>旧库迁移</span></a></li>
        <li data-panel="migP4"><a><span class="icon is-small"><i data-lucide="user-check"></i></span><span>无主指定</span></a></li>
        <li data-panel="migP5"><a><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>新媒标记</span></a></li>
      </ul>
    </div>

    <% ' ---- 〇、迁移准备：工具包文件清单与导入校验数据（全部只读）----
       tkFso = Server.CreateObject("Scripting.FileSystemObject")
       tkList = Array("README.md", "TECHNICAL.md", "migrate.cmd", "Migrate.ps1", _
                      "Convert-DocToHtml.ps1", "MigrateConfig.bas", "DataMigrate.bas", "ExportOLE.bas", _
                      "ExportDocMeta.bas", "migrate.config.ini")
       tkDesc = Array("操作手册（运维看这份）", "开发维护说明（编码约定/配置对照）", "唯一入口（批处理）", _
                      "编排器：预检/元数据/转换/报告", _
                      "正文转换引擎（Word COM，LibreOffice 为后备）", "公共模块：读取 migrate.config.ini", _
                      "第 ① 步：库内过渡迁移（Access 模块）", "第 ② 步：导出 .doc（Access 模块）", _
                      "第 ③ 步：导出元数据（Access 模块）", "唯一配置（随包可用；建议用下面第 2 步按你的路径重新生成）")
       tkRows = ""
       For tkI = 0 To UBound(tkList)
           tkName = tkList(tkI)
           tkPath = Server.MapPath("migrate/" & tkName)
           tkSize = "—"
           If tkFso.FileExists(tkPath) Then tkSize = FormatNumber(tkFso.GetFile(tkPath).Size / 1024, 1) & " KB"
           tkRows = tkRows & "<tr><td><a href=""migrate/" & tkName & """ download><code>" & tkName & _
                    "</code></a></td><td class=""has-text-grey"">" & tkSize & "</td><td>" & tkDesc(tkI) & "</td></tr>"
       Next
       Set tkFso = Nothing

       ' 已有正文行数（用于「导入后校验」）
       prepFilled = 0
       If stDocOld Then
           On Error Resume Next
           Set rOld = Q("SELECT COUNT(*) AS cnt FROM doc_old WHERE DocContent IS NOT NULL AND DocContent <> ''")
           prepFilled = ValLng(rOld("cnt") & "")
           rOld.Close
           Set rOld = Nothing
           On Error GoTo 0
       End If

       ' 校验结论（仅点击「重新校验」后显示）
       prepVerdict = "" : prepVerdictCls = "is-info"
       If prepTick Then
           If Not stDocOld Then
               prepVerdict = "doc_old 中间表尚未建立：请先到「结构体检」执行一次转换（会按需补建表）。"
               prepVerdictCls = "is-warning"
           ElseIf oldTotal = 0 Then
               prepVerdict = "doc_old 还是空的：请先在 Windows 上运行离线工具包（① DataMigrate → ② ExportOLE → ③ ExportDocMeta → migrate.cmd meta），完成后本页数字会自动更新。"
               prepVerdictCls = "is-warning"
           ElseIf prepFilled = 0 Then
               prepVerdict = "已导入 " & oldTotal & " 行元数据，但正文还是空的：请继续运行第 ⑤ 步 migrate.cmd convert（可重复执行，自动跳过已完成）。"
               prepVerdictCls = "is-warning"
           ElseIf prepFilled < oldTotal Then
               prepVerdict = "部分完成：正文 " & prepFilled & "/" & oldTotal & " 行。再运行一次 migrate.cmd convert 可补齐剩余 " & (oldTotal - prepFilled) & " 行。"
               prepVerdictCls = "is-info"
           Else
               prepVerdict = "正文齐备（" & prepFilled & "/" & oldTotal & " 行）。可以到「旧库迁移」开始迁入正式库。"
               prepVerdictCls = "is-success"
           End If
       End If
    %>

    <!-- ===== 〇、迁移准备（离线工具包 + 导入校验） ===== -->
    <div class="box<%If Not prepFresh Then%> is-hidden<%End If%>" id="migP0">
      <h2 class="title is-5">〇、迁移准备（从旧系统迁入数据）</h2>
      <p class="help mb-2">
        旧系统数据在 <strong>Access</strong> 库中，正文是 OLE 包装的 .doc 二进制（示例库 200M 以上），
        无法用网页上传、也难以在服务端转换——必须在<strong>装有 Access 与 Word 的 Windows 电脑</strong>上，
        用下面的离线工具包完成取数与转换；产物直接写入本站数据库的中间表 <code>doc_old</code>，
        再回到本页完成迁入与体检。全过程幂等，可中断、可重复执行。
      </p>

      <h3 class="title is-6 mt-4">1. 下载离线工具包</h3>
      <p class="help mb-2">
        把下列文件放到 Windows 机器的<strong>同一个目录</strong>（默认 <code>D:\Migrate\toolkit\</code>，可自定），
        先读 <code>README.md</code>；首次务必先运行 <code>migrate.cmd check</code> 做预检。
      </p>
      <div class="table-container">
        <table class="table is-fullwidth is-narrow is-size-7">
          <thead><tr><th style="width:16em;">文件</th><th style="width:7em;">大小</th><th>用途</th></tr></thead>
          <tbody><%=tkRows%></tbody>
        </table>
      </div>

      <h3 class="title is-6 mt-4">2. 生成配置（不含口令）</h3>
      <p class="help mb-2">
        填好后生成 <code>migrate.config.ini</code>，与工具包放在同一目录——它是工具包的<strong>唯一配置</strong>：
        命令行脚本与三个 Access 模块都读这一份，路径/表名只需在这里生成一次。
        数据库<strong>口令不写入文件</strong>：运行工具包时用 <code>set MYSQL_PWD=口令</code> 提供。
        <%If prepRoot <> "D:\Migrate" Then%><span class="has-text-warning-dark">工作目录不是默认的 D:\Migrate 时，三个 .bas 里的 CFG_INI 常量（各一处，指向本文件）需同步修改，migrate.cmd check 会核对。</span><%End If%>
      </p>
      <form method="post" action="admin_migrate.asp?act=prep">
        <div class="sr-filters">
          <div class="sr-field">
            <label class="label" for="p_root">Windows 工作目录</label>
            <div class="control"><input class="input is-small" type="text" id="p_root" name="p_root" value="<%=Server.HTMLEncode(prepRoot)%>" size="20"></div>
          </div>
          <div class="sr-field">
            <label class="label" for="p_mdb">旧库副本路径</label>
            <div class="control"><input class="input is-small" type="text" id="p_mdb" name="p_mdb" value="<%=Server.HTMLEncode(prepMdb)%>" size="26" placeholder="D:\Migrate\g3.mdb"></div>
          </div>
          <div class="sr-field">
            <label class="label" for="p_host">数据库主机</label>
            <div class="control"><input class="input is-small" type="text" id="p_host" name="p_host" value="<%=Server.HTMLEncode(prepHost)%>" size="14"></div>
          </div>
          <div class="sr-field">
            <label class="label" for="p_port">端口</label>
            <div class="control"><input class="input is-small" type="text" id="p_port" name="p_port" value="<%=Server.HTMLEncode(prepPort)%>" size="6"></div>
          </div>
          <div class="sr-field">
            <label class="label" for="p_db">数据库名</label>
            <div class="control"><input class="input is-small" type="text" id="p_db" name="p_db" value="<%=Server.HTMLEncode(prepDb)%>" size="12" placeholder="如 gjxt"></div>
          </div>
          <div class="sr-field">
            <label class="label" for="p_user">数据库账号</label>
            <div class="control"><input class="input is-small" type="text" id="p_user" name="p_user" value="<%=Server.HTMLEncode(prepUser)%>" size="12"></div>
          </div>
          <div class="sr-field sr-actions">
            <div class="field mb-0"><div class="control">
              <button class="button is-small is-link" type="submit">生成配置</button>
            </div></div>
          </div>
        </div>
      </form>
      <%If prepErr <> "" Then%>
      <div class="notification is-danger is-light py-2 is-size-7 mb-0 mt-2"><%=Server.HTMLEncode(prepErr)%></div>
      <%End If%>
      <%If prepDone Then%>
      <div class="notification is-success is-light py-2 is-size-7 mb-0 mt-2">
        配置已生成：点击下载并保存为 <code>migrate.config.ini</code>（UTF-8），放到工具包目录即可（三个 .bas 的 CFG_INI 默认就指向那里）。
      </div>
      <a class="button is-small is-link mt-2" href="migrate_dl.asp?<%=prepQs%>"><span class="icon is-small"><i data-lucide="download"></i></span><span>下载 migrate.config.ini</span></a>
      <%End If%>

      <h3 class="title is-6 mt-4">3. 导入后校验</h3>
      <div class="table-container">
        <table class="table is-narrow is-size-7 mb-2">
          <tbody>
            <tr>
              <td style="width:12em;">doc_old 中间表</td>
              <td><%If stDocOld Then%><span class="tag is-success is-light">已建</span><%Else%><span class="tag is-danger is-light">未建</span>——请先到「结构体检」执行一次转换（会按需补建）<%End If%></td>
            </tr>
            <tr><td>元数据行数</td><td><strong><%=oldTotal%></strong> 行（工具包第 ①~④ 步的产物）</td></tr>
            <tr>
              <td>已有正文</td>
              <td><strong><%=prepFilled%></strong> 行<%If oldTotal > 0 And prepFilled < oldTotal Then%> · 尚缺 <strong><%=oldTotal - prepFilled%></strong> 行（重跑 <code>migrate.cmd convert</code> 会自动跳过已完成）<%End If%></td>
            </tr>
            <tr>
              <td>已迁入正式库</td>
              <td><strong><%=oldMigrated%></strong> 行（台账 doc_old_map）<%If oldTotal > 0 And oldMigrated < oldTotal Then%> · 待迁移 <strong><%=oldPending%></strong> 行<%End If%></td>
            </tr>
          </tbody>
        </table>
      </div>
      <%If prepTick Then%>
      <div class="notification <%=prepVerdictCls%> is-light py-2 is-size-7 mb-0"><%=prepVerdict%></div>
      <%End If%>
      <div class="buttons mt-2">
        <a class="button is-small is-light" href="admin_migrate.asp?act=tcheck"><span class="icon is-small"><i data-lucide="clipboard-check"></i></span><span>重新校验</span></a>
        <a class="button is-small is-link" href="admin_migrate.asp#migP3"><span class="icon is-small"><i data-lucide="folder-input"></i></span><span>去「旧库迁移」</span></a>
      </div>
    </div>

    <!-- ===== 一、结构体检与增补 ===== -->
    <div class="box<%If prepFresh Then%> is-hidden<%End If%>" id="migP1">
      <h2 class="title is-5">一、结构体检与增补</h2>
      <p class="help mb-2">「执行转换」时缺失项自动补建（ALTER/CREATE，缺失才建）；就绪项不触碰。DocPlain 与 doc_reporters 由公共自适应层（docplain.asp）按需补建。库中若存在旧的单人计分列（doc.score），会自动转换到绑定表后移除——全新安装的站点不会出现该列，无需处理。</p>
      <div class="table-container">
      <table class="table is-fullwidth is-narrow">
        <thead><tr><th style="width:14em;">目标结构</th><th>用途（新功能依赖）</th><th style="width:9em;">状态</th></tr></thead>
        <tbody>
          <tr>
            <td>doc.DocPlain（生成列）</td>
            <td>正文匹配搜索/旧稿标签化的预剥离纯文本列（较逐行运行时正则约 28 倍提速）</td>
            <td><%If stDocPlain Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-warning">缺失·将增补</span><%End If%></td>
          </tr>
          <tr>
            <td>doc_reporters（绑定表）</td>
            <td>一稿多记者绑定与分别打分（稿件×记者粒度，主记者固定绑定）</td>
            <td><%If stRepTbl Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-warning">缺失·将增补</span><%End If%></td>
          </tr>
          <tr>
            <td>doc.status / type /<br>modder / modtime</td>
            <td>审稿流程与稿件类型（标准/新媒）字段；补列后空值规范化为未审/标准<%If Not stStatusGrpOk Then%><br><span class="has-text-danger is-size-7">缺失列：<%=Server.HTMLEncode(Trim(stStatusGrpMiss))%></span><%End If%></td>
            <td><%If stStatusGrpOk Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-warning">缺失·将增补</span><%End If%></td>
          </tr>
          <tr>
            <td>oauser.sec_q / sec_a</td>
            <td>记者自助注册与登录页「忘记密码」密保找回（答案仅存 MD5 摘要）</td>
            <td><%If stSqOk Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-warning">缺失·将增补</span><%End If%></td>
          </tr>
          <tr>
            <td>tags / doc_tags</td>
            <td>专栏标签与稿件挂接关联</td>
            <td><%If stTags And stDocTags Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-danger">缺失</span><%End If%></td>
          </tr>
        </tbody>
      </table>
      </div>
    </div>

    <!-- ===== 二、数据体检与转换 ===== -->
    <div class="box is-hidden" id="migP2">
      <h2 class="title is-5">二、数据体检与转换</h2>
      <p class="help mb-2">记者计分绑定口径：主记者补绑定、悬空主记者按绑定回填、悬空绑定清理。转换仅在点击「执行转换」后进行。</p>
      <div class="table-container">
      <table class="table is-fullwidth is-narrow">
        <thead><tr><th style="width:16em;">体检项</th><th style="width:7em;">数量</th><th>说明与处理方式</th></tr></thead>
        <tbody>
          <tr><td>稿件总数</td><td><%=dTotal%></td><td class="has-text-grey">—</td></tr>
          <tr><td>主记者有效</td><td><%=dRepOk%></td><td class="has-text-grey">Reporter 关联用户存在；转换时为其补齐绑定表行（当前待补 <%=dBindMissing%> 行）</td></tr>
          <tr>
            <td>主记者缺失/悬空</td><td><%=dRepBad%></td>
            <td><%If dRepBad = 0 Then%><span class="has-text-grey">无待处理数据</span><%Else%>Reporter 为空/0/指向已删除用户（列表显示「未知记者」）；其中 <strong><%=dRepHeal%></strong> 篇可按绑定表自动回填首记者<%If dRepBad - dRepHeal > 0 Then%>，其余 <%=dRepBad - dRepHeal%> 篇无绑定可回填、需人工处理<%End If%><%End If%></td>
          </tr>
          <tr><td>绑定行总数</td><td><%If repReady Then%><%=dBindRows%><%Else%><span class="has-text-grey">表未就绪</span><%End If%></td><td class="has-text-grey">doc_reporters 现存记录</td></tr>
          <tr><td>悬空绑定行</td><td><%If repReady Then%><%=dBindOrphan%><%Else%><span class="has-text-grey">表未就绪</span><%End If%></td><td class="has-text-grey">指向不存在稿件/用户，转换时清除</td></tr>
        </tbody>
      </table>
      </div>
      <%If dataErr <> "" Then%>
      <p class="help mb-0 has-text-danger">数据体检异常：<%=Server.HTMLEncode(dataErr)%></p>
      <%End If%>
      <%If Not repReady Then%>
      <p class="help mb-0 has-text-warning-dark">doc_reporters 表缺失：执行转换时将自动建表（若库中存在旧的单人计分列，会一并转换入表）。</p>
      <%End If%>

      <form method="post" action="admin_migrate.asp?act=convert" class="mt-3" data-confirm="确认执行结构增补、数据转换、主记者自愈与台账回挂（doc_old 有承接数据时）？&#10;操作幂等，可重复执行；不会修改既有有效数据。">
        <button class="button is-primary is-link" type="submit">
          <span class="icon is-small"><i data-lucide="arrow-right-left"></i></span>
          <span>执行转换</span>
        </button>
        <p class="help mb-0 mt-1">按钮执行：结构增补 + 数据转换 + 自愈 + 台账回挂（仅 doc_old 有承接数据时）。执行后本会话立即生效；其他在线用户需重新登录后刷新结构缓存。</p>
      </form>
    </div>

    <!-- ===== 三、doc_old 旧库稿件迁移 ===== -->
    <div class="box is-hidden" id="migP3">
      <h2 class="title is-5">三、doc_old 旧库稿件迁移</h2>
      <p class="help mb-2">将 doc_old 中承接的旧系统稿件（元数据 + 清洗后 HTML 正文）正式迁入稿件库。迁移只读取源表、绝不修改或删除 doc_old 数据；逐行在台账表 doc_old_map 记录对应关系（含原旧库记者ID 备查），重复执行自动跳过已迁移行。主记者按旧库 Reporter 值回挂（仅当该用户在本系统存在并补建绑定），缺失/悬空者导入后列入下方清单，点击「编辑」在稿件页点击主记者徽章即可搜索改派。</p>
<%If Not stDocOld Then%>
      <p class="help mb-0 has-text-warning-dark">doc_old 表不存在：本库无旧数据可迁移。如需承接旧系统数据，请先将导出数据装入 doc_old 表（必含列：id, DocTitle, DocContent, DocData, Reporter；可选列：gjdata, modder, modtime, status, type——缺失列按安全默认值自动处理）。</p>
<%Else%>
      <div class="table-container">
      <table class="table is-fullwidth is-narrow">
        <thead><tr><th style="width:12em;">统计项</th><th style="width:7em;">数量</th><th>说明</th></tr></thead>
        <tbody>
          <tr><td>doc_old 总数</td><td><%=oldTotal%></td><td class="has-text-grey">原始承接数据（只读，迁移不触碰）</td></tr>
          <tr><td>已迁入稿件库</td><td><%=oldMigrated%></td><td class="has-text-grey">台账 doc_old_map 已记录对应关系<%If oldFixCnt > 0 Then%>，其中 <strong><%=oldFixCnt%></strong> 篇主记者待人工指定（见下）<%End If%></td></tr>
          <tr><td>待迁移</td><td><%=oldPending%></td><td class="has-text-grey">其中记者可回挂 <%=oldPendOk%> 篇、需人工指定主记者 <%=oldPendBad%> 篇</td></tr>
        </tbody>
      </table>
      </div>
      <%If oldPending > 0 Then%>
      <div class="table-container">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th style="width:7em;">旧库ID</th><th>标题样例（待迁移最新 10 条）</th><th style="width:11em;">提交时间</th><th style="width:7em;">记者</th></tr></thead>
        <tbody><%=oldSampleHtml%></tbody>
      </table>
      </div>
      <div class="field mt-2 mb-0">
        <progress id="oldMigBar" class="progress is-link is-small" value="0" max="<%=oldPending%>" style="display:none;"></progress>
        <button id="oldMigBtn" class="button is-primary is-link" type="button" onclick="runOldMigrate(<%=oldPending%>);">
          <span class="icon is-small"><i data-lucide="folder-input"></i></span>
          <span>开始迁移（每批 200 篇自动连续执行）</span>
        </button>
        <p id="oldMigStat" class="help mb-0 mt-1">迁移在浏览器端分批执行直至完成，完成后本页自动刷新；中断可重新点击继续，不会重复迁移。</p>
      </div>
      <%End If%>
      <%If oldFixCnt > 0 Then%>
      <hr class="my-3">
      <p class="mb-1 is-size-7"><strong><%=oldFixCnt%></strong> 篇已迁移稿件的主记者缺失/悬空，需人工指定（最多列出 20 篇；可在下方「四、无主稿件批量指定」中批量处理，或在编辑页点击主记者徽章搜索改派；若已按旧系统ID重建用户，重新「执行转换」即可自动按台账回挂）：原旧库记者ID 供核对。</p>
      <div class="table-container">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th style="width:8em;">记录号</th><th>标题</th><th style="width:10em;">原旧库记者ID</th></tr></thead>
        <tbody><%=oldFixHtml%></tbody>
      </table>
      </div>
      <%End If%>
<%End If%>
    </div>

    <!-- ===== 四、无主稿件批量指定 ===== -->
    <div class="box is-hidden" id="migP4">
      <h2 class="title is-5">四、无主稿件批量指定</h2>
      <p class="help mb-2">将一篇、数篇或全部无主稿件（主记者为空）批量指定给一位或多位记者：勾选稿件 → 搜索并按顺序勾选记者 → 确认执行。第一位勾选的记者设为主记者（主要得分），其余自动补建合作绑定；仅更新主记者为空的稿件，绝不触碰已有主记者的数据。</p>
<%If unassnCnt = 0 Then%>
      <p class="help mb-0 has-text-success-dark">当前没有无主稿件。</p>
<%Else%>
      <p class="is-size-7 mb-1">共 <strong><%=unassnCnt%></strong> 篇无主稿件<%If unassnOver Then%>，以下列出前 500 篇（请分批处理）<%End If%>；「来源」为 doc_old 台账留档的原旧库记者ID，供按旧系统对号。</p>
      <div class="field is-grouped mb-1">
        <label class="checkbox is-size-7"><input type="checkbox" id="uaAll"> <strong>全选 / 全不选</strong></label>
        <span class="is-size-7 has-text-grey">已选稿件：<span id="uaDocsSelCnt" class="has-text-weight-bold">0</span> 篇</span>
      </div>
      <div class="table-container" style="max-height:22rem; overflow-y:auto;">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th style="width:4em;">勾选</th><th style="width:7em;">记录号</th><th>标题</th><th style="width:9em;">提交时间</th><th style="width:8em;">来源</th></tr></thead>
        <tbody><%=unassnHtml%></tbody>
      </table>
      </div>
      <hr class="my-3">
      <div class="field mb-1">
        <div class="control has-icons-left" style="max-width:22rem;">
          <input class="input is-small" type="text" id="uaUserSearch" placeholder="搜索记者姓名或 ID 筛选候选">
          <span class="icon is-small is-left"><i data-lucide="search"></i></span>
        </div>
      </div>
      <div class="ua-user-grid" id="uaUserGrid"><%=uaUserHtml%></div>
      <p class="is-size-7 mt-2 mb-1">选中顺序（第一位 = 主记者）：<span id="uaPickChips" class="ua-pick-chips"><span class="has-text-grey">尚未选择记者</span></span></p>
      <button id="uaAssignBtn" class="button is-primary is-link" type="button">
        <span class="icon is-small"><i data-lucide="user-check"></i></span>
        <span>将所选稿件指定给所选记者</span>
      </button>
      <p class="help mb-0 mt-1">执行后立即生效并从本清单移除；绑定按「一稿多记」口径补建，可对不同批次重复执行。</p>
<%End If%>
    </div>

    <!-- ===== 五、新媒用稿标记 ===== -->
    <div class="box is-hidden" id="migP5">
      <h2 class="title is-5">五、新媒用稿标记</h2>
      <p class="help mb-2">按旧稿标题中的【新媒用稿】标记一键回填稿件类型（含【新媒用稿】→ 新媒，否则 → 标准），随迁移体检一并处理，无需跳转独立页面。操作幂等，可重复执行；无标记的手工指定类型会被覆盖为标准，执行前请确认口径。编辑（非管理员）亦可在「标签管理」页执行相同回填，并配置未标记提醒阈值。</p>
      <div class="table-container">
      <table class="table is-fullwidth is-narrow">
        <tbody>
          <tr><th style="width:14em;">稿件总数</th><td><%=mkTotal%></td></tr>
          <tr><th>标题含【新媒用稿】</th><td><%=mkTag%></td></tr>
          <tr><th>当前新媒（type=1）</th><td><%=mkType1%></td></tr>
          <tr><th>当前标准（type=0）</th><td><%=mkType0%></td></tr>
        </tbody>
      </table>
      </div>
      <%If mkTag > 0 Then%>
      <div class="table-container">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th style="width:7em;">ID</th><th>标题样例（最新 30 条）</th><th style="width:7em;">当前类型</th></tr></thead>
        <tbody><%=mkSampleHtml%></tbody>
      </table>
      </div>
      <%End If%>
      <a class="button is-primary is-link mt-2" href="admin_migrate.asp?act=docmark&amp;go=1" data-confirm="确认按【新媒用稿】标题标签回填全部稿件类型？含标记 → 新媒，无标记 → 标准（幂等，可重复执行）。"><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>执行回填</span></a>
    </div>

    <div class="buttons mt-4">
      <a class="button is-light" href="admin.asp">返回管理中心</a>
      <a class="button is-light" href="tags.asp">标签管理（含旧专栏标签化）</a>
    </div>
      </div>
    </div>
  </div>
</section>

<script src="js/admin_migrate.js?v=20260929"></script>

<!--#include file="pagefoot.asp"-->
</body>
</html>
