<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="idalloc.asp" -->
<%
' 标签管理（编辑/管理员）：全站标签的增加、删除、重命名与样式（背景色）编辑
' tags(id, name, color) —— doc_tags(doc_id, tags_id) 以外键关联
' 页面结构与样式与用户列表（userlist.asp）统一：顶部检索 + 表格 + 分页
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用；管理员在管理中心内使用，
' 编辑经导航栏进入时左栏仅显示标签管理一项）
Dim adminCur
adminCur = "tags"

Dim msg, strSql, rs, rsCount
Dim pageNo, i, totalRecords, totalPages
Dim kw, strWhere, strKwUrl, pagerBase
Dim act, actId, actName, actColor, palette, paletteName, i2
Dim cnt
Const PAGE_SIZE = 20
msg = ""

' —— SQL 字面量安全化 ——
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

' LIKE 通配符转义（\ % _ 前加 \，默认转义符即 \）
Function SqlLike(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "%", "\%")
    t = Replace(t, "_", "\_")
    t = Replace(t, "'", "''")
    SqlLike = t
End Function

' 【G3DB 迁移】只读查询统一经 Q()：G3DB 优先，失败回退 ADODB（SQL 文本两路
' 完全一致；值经 SqlStr/SqlLike 转义、id 经 CLng 守卫，无注入面）。
' 写入分工：save/del/nmthresh/docmark 走 g3.Exec（无失败面或幂等）；
' add/colapply 的显式 ID INSERT 保留 ADODB——g3.Exec 失败静默（2026-09-24
' 探针实证：主键冲突/坏 SQL 均 err=0 且不落库），断层 ID 竞态下的重名
' 兜底依赖 ADODB 正确抛 Err 走原有提示语义
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then Set r = conn.Execute(sql)
    Set Q = r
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

' 样式色板（供下拉选择）：名称友好展示，选中项以色块背景呈现，值仍为 HEX
paletteName = Array("浅蓝", "米黄", "浅绿", "粉红", "淡紫", "天蓝", "杏色", "浅灰")
palette = Array("#E5ECF9", "#FCF3CF", "#D4EFDF", "#FADBD8", "#E8DAEF", "#D6EAF8", "#FDEBD0", "#EAECEE")

' 同名标签唯一性检查（excludeId 为编辑自身ID，新增传 0；数据库另有唯一索引兜底）
Function TagNameExists(ByVal sName, ByVal excludeId)
    Dim c
    TagNameExists = False
    If sName = "" Then Exit Function
    If excludeId > 0 Then
        Set c = Q("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName) & " AND id<>" & excludeId)
    Else
        Set c = Q("SELECT COUNT(*) AS cnt FROM tags WHERE name=" & SqlStr(sName))
    End If
    If CLng(c("cnt")) > 0 Then TagNameExists = True
    c.Close
    Set c = Nothing
End Function

' ===== 旧专栏标签化辅助（自 fix_doctype.asp 并入，逻辑与口径保持一致） =====

' 数值安全转换：NULL/空串等异常值回退 0，杜绝 CLng("") 抛 Type Mismatch
Function ValLng(ByVal v)
    If IsArray(v) Then
        ValLng = 0
        Exit Function
    End If
    v = Trim(v & "")
    If IsNumeric(v) Then ValLng = CLng(v) Else ValLng = 0
End Function

' 专栏名规范化：剔除用户可能连同【】一起粘贴的括号与首尾空白（长度上限与标签一致）
Function NormalizeCol(ByVal s)
    s = Trim(s & "")
    s = Replace(s, "【", "")
    s = Replace(s, "】", "")
    s = Trim(s)
    If Len(s) > 50 Then s = Left(s, 50)
    NormalizeCol = s
End Function

' 关键字空白剥离：剔除全部空白（含全角空格 U+3000）。
' 旧稿专栏名中的空格经 Word/HTML 转换后被 <span> 切断、剥标签后空白数量不定，
' 双侧（关键字与文本）统一剔除空白后比对，空格数量/类型差异全部免疫。
' 纯字符遍历实现（跨平台约束：不使用 RegExp 对象）
Function StripSpace(ByVal s)
    Dim t, i, ch, keep
    t = s & ""
    keep = ""
    For i = 1 To Len(t)
        ch = Mid(t, i, 1)
        If ch <> " " And ch <> vbTab And ch <> vbCr And ch <> vbLf And _
           ch <> vbVerticalTab And ch <> vbFormFeed And ch <> ChrW(12288) Then
            keep = keep & ch
        End If
    Next
    StripSpace = keep
End Function

' 匹配模式 → LIKE 模式串（kw 已过 SqlLike 转义）
' marker：仅匹配【专栏名】标记（旧稿标题的专栏前缀规范写法）
' any   ：标题或正文包含关键字即可
Function BuildPattern(ByVal kwEsc, ByVal mode)
    If mode = "any" Then
        BuildPattern = "%" & kwEsc & "%"
    Else
        BuildPattern = "%【" & kwEsc & "】%"
    End If
End Function

' 标题侧文本规范化表达式（剔除全部空白；标题短，正则开销可忽略）
Function TitlePlainExpr()
    TitlePlainExpr = "REGEXP_REPLACE(DocTitle, '[[:space:]　]+', '')"
End Function

' 正文匹配表达式（docplain.asp 自适应口径的内联版）：有 DocPlain 生成列用列名
' （快），缺列回退运行时正则（慢但正确）。本页未包含 docplain.asp（AxonASP
' 对既有页面新增 include 不生效），此处仅轻量探测列存在性并缓存 Session，
' 补建由含 docplain.asp 的页面（搜索/编辑/计分/迁移体检）负责
Function ColContentExpr()
    Dim rsP, hasP
    If IsEmpty(Session("DocPlainReady")) Then
        hasP = False
        On Error Resume Next
        Set rsP = Q("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS" & _
                               " WHERE TABLE_SCHEMA = DATABASE()" & _
                               " AND TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocPlain'")
        If Err.Number = 0 Then
            hasP = Not rsP.EOF
            rsP.Close
        Else
            Err.Clear
        End If
        Set rsP = Nothing
        On Error GoTo 0
        Session("DocPlainReady") = hasP
    End If
    If Session("DocPlainReady") Then
        ColContentExpr = "DocPlain"
    Else
        ColContentExpr = "REGEXP_REPLACE(REGEXP_REPLACE(COALESCE(DocContent,''),'<[^>]+>',' '),'[[:space:]　]+','')"
    End If
End Function

' —— 处理操作（完成后回列表并保留检索关键字） ——
' kw 须在操作分支前取值（删除/保存后的重定向会回传该参数）
kw = Trim(Request.QueryString("kw") & "")
act = Request.QueryString("act") & ""
actId = Request.QueryString("id") & ""
If actId = "" Or Not IsNumeric(actId) Then
    actId = 0
Else
    actId = CLng(actId)
End If

Select Case act
    Case "add"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, 0) Then
            msg = "同名标签已存在，请直接使用或换个名称"
        Else
            On Error Resume Next
            ' ID 断层复用：显式分配最小可用ID（doc_tags 引用守卫），无空闲则追加。
            ' 【CONN_MODE Stage B1】G3DB 路径：NextFreeIdG3 分配 + g3.Exec 参数化
            ' + 写后回查（g3.Exec 失败静默——探针实证；回查未确认视同重名兜底）
            Dim tagAddOk, rsV2, nextTagId
            tagAddOk = False
            If g3Ready Then
                nextTagId = NextFreeIdG3(g3, "tags", "doc_tags", "tags_id")
                g3.Exec "INSERT INTO tags (id, name, color) VALUES (?, ?, ?)", nextTagId, actName, actColor
                If Err.Number <> 0 Then Err.Clear
                Set rsV2 = g3.Query("SELECT id FROM tags WHERE id=?", nextTagId)
                If Not IsEmpty(rsV2) Then
                    If Not rsV2.EOF Then tagAddOk = True
                    rsV2.Close
                End If
                Set rsV2 = Nothing
            Else
                nextTagId = NextFreeId(conn, "tags", "doc_tags", "tags_id")
                conn.Execute "INSERT INTO tags (id, name, color) VALUES (" & nextTagId & ", " & SqlStr(actName) & ", " & SqlStr(actColor) & ")"
                If Err.Number = 0 Then tagAddOk = True
            End If
            If Not tagAddOk Then
                ' 数据库唯一索引兜底（并发场景）
                msg = "同名标签已存在，请直接使用或换个名称"
                On Error GoTo 0
            Else
                On Error GoTo 0
                If g3Ready Then
                    g3.Close
                    Set g3 = Nothing
                End If
                conn.Close
                Set conn = Nothing
                ' 回全量列表（不带 kw 过滤）：原先回传 kw=新名 会把列表过滤成
                ' 仅剩新标签一条，看起来像"全站只有这一个标签"（与旧专栏挂接
                ' 流程原地渲染、列表不过滤的行为不一致）；改以 added 参数携带回执
                Response.Redirect "tags.asp?added=" & Server.URLEncode(actName)
                Response.End
            End If
        End If
    Case "save"
        actName = Trim(Request.Form("name") & "")
        actColor = TagColor(Request.Form("color"))
        If actId = 0 Then
            msg = "未指定标签"
        ElseIf actName = "" Then
            msg = "标签名称不能为空"
        ElseIf Len(actName) > 50 Then
            msg = "标签名称不能超过 50 字"
        ElseIf TagNameExists(actName, actId) Then
            msg = "同名标签已存在，请换个名称"
        Else
            On Error Resume Next
            ' 【G3DB 迁移】参数化 UPDATE + 写后回查（g3.Exec 失败静默——探针
            ' 实证，回查未确认则回退 ADODB 原拼接，重名竞态由 ADODB 正确抛 Err）
            Dim saveOkT, rsV
            saveOkT = False
            If g3Ready Then
                g3.Exec "UPDATE tags SET name=?, color=? WHERE id=?", actName, actColor, actId
                If Err.Number <> 0 Then Err.Clear
                Set rsV = g3.Query("SELECT id FROM tags WHERE id=? AND name=?", actId, actName)
                If Not IsEmpty(rsV) Then
                    If Not rsV.EOF Then saveOkT = True
                    rsV.Close
                End If
                Set rsV = Nothing
            End If
            If Not saveOkT Then
                conn.Execute "UPDATE tags SET name=" & SqlStr(actName) & ", color=" & SqlStr(actColor) & " WHERE id=" & actId
            End If
            If Err.Number <> 0 Then
                msg = "保存失败：标签名称可能已被占用"
                On Error GoTo 0
            Else
                On Error GoTo 0
                If g3Ready Then
                    g3.Close
                    Set g3 = Nothing
                End If
                conn.Close
                Set conn = Nothing
                ' 保留用户既有检索关键字（原先回传 kw=新名 会劫持检索框：
                ' 未搜索时列表被过滤成仅剩本条，改名后原关键字下反而找不到该行）
                Response.Redirect "tags.asp?kw=" & Server.URLEncode(kw)
                Response.End
            End If
        End If
    Case "del"
        If actId = 0 Then
            msg = "未指定标签"
        Else
            ' 先清理稿件关联再删标签：无论外键是否配置级联删除均安全
            ' 【G3DB 迁移】参数化 DELETE（PK 点删无失败面）
            If g3Ready Then
                g3.Exec "DELETE FROM doc_tags WHERE tags_id=?", actId
                g3.Exec "DELETE FROM tags WHERE id=?", actId
            Else
                conn.Execute "DELETE FROM doc_tags WHERE tags_id=" & actId
                conn.Execute "DELETE FROM tags WHERE id=" & actId
            End If
            If g3Ready Then
                g3.Close
                Set g3 = Nothing
            End If
            conn.Close
            Set conn = Nothing
            Response.Redirect "tags.asp?kw=" & Server.URLEncode(kw)
            Response.End
        End If
End Select

' —— 旧专栏标签化（act=colsearch 预览 / colapply 执行；编辑/管理员均可用） ——
' 流程：输入旧专栏名称搜索 → 核对匹配稿件样例 → 确认后创建（或复用）同名标签
' 并批量挂接。搜索范围为标题与正文全文（专栏头可能位于正文首行等区域），双侧
' 空白不敏感（关键字与文本均剔除全部空白后比对，正文剥离 HTML 标签），带空格
' 专栏名、空格被内联标签切断均可命中。挂接以 NOT IN 去重，重复执行安全（幂等）
Dim colKw, colMode, colColor, colPattern, colMatch
Dim colShow, matchedTotal, sampleHtml
Dim colTagId, colTagIsNew, colExistsId, colAlreadyCnt, colAttachCnt, colMsg
Dim sTmp2   ' i2 已在页首 Dim 块声明，勿重复
colKw = ""
colMode = "marker"
colColor = "#E5ECF9"
colShow = False
matchedTotal = 0
sampleHtml = ""
colTagId = 0
colTagIsNew = False
colExistsId = 0
colAlreadyCnt = 0
colAttachCnt = -1        ' -1 = 尚未执行挂接
colMsg = ""

If act = "colsearch" Or act = "colapply" Then
    ' 与「增加」共用 name 字段（同一表单双动作按钮，见页面新增标签框）
    colKw = NormalizeCol(Request.Form("name"))
    If Request.Form("mode") = "any" Then colMode = "any"
    colColor = TagColor(Request.Form("color"))
    ' 纯空白关键字视为未输入（空白不参与匹配）
    If StripSpace(colKw) = "" Then colKw = ""
    If colKw = "" Then msg = "请先输入标签名称，再搜索旧稿挂接"
End If

If colKw <> "" Then
    ' 统一封装为带括号的布尔片段，OR 组合优先级不出错；
    ' 各查询（计数/抽样/已挂检查/挂接）全部复用，保证口径一致
    colPattern = BuildPattern(SqlLike(StripSpace(colKw)), colMode)
    colMatch = "(" & TitlePlainExpr() & " LIKE '" & colPattern & "' " & _
        "OR " & ColContentExpr() & " LIKE '" & colPattern & "')"

    ' 同名标签检查：搜索/执行两阶段都显示，确认前即知晓将建新还是复用
    Set rsCount = Q("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
    If Not rsCount.EOF Then colExistsId = ValLng(rsCount("id") & "")
    rsCount.Close
    Set rsCount = Nothing

    ' 匹配总数（预览与执行都需要）
    Set rsCount = Q("SELECT COUNT(*) AS cnt FROM doc WHERE " & colMatch)
    matchedTotal = ValLng(rsCount("cnt") & "")
    rsCount.Close
    Set rsCount = Nothing

    ' 预览抽样：匹配稿件（最新 30 条），命中位置按规范化标题判定
    colShow = True
    sampleHtml = ""
    Set rsCount = Q("SELECT id, DocTitle, IF(" & TitlePlainExpr() & _
        " LIKE '" & colPattern & "',1,0)+0 AS hitTitle FROM doc WHERE " & colMatch & _
        " ORDER BY id DESC LIMIT 30")
    Do While Not rsCount.EOF
        ' 【引擎规避 2.3.22】循环体内单行 If/Then/Else 改块状（编译器块栈缺陷）
        If ValLng(rsCount("hitTitle") & "") = 1 Then
            sTmp2 = "标题"
        Else
            sTmp2 = "正文"
        End If
        sampleHtml = sampleHtml & "<tr><td>" & ValLng(rsCount("id") & "") & "</td><td>" & _
            Server.HTMLEncode(rsCount("DocTitle") & "") & "</td><td>" & sTmp2 & "</td></tr>"
        rsCount.MoveNext
    Loop
    rsCount.Close
    Set rsCount = Nothing

    If act = "colapply" Then
        ' 1. 建标签或复用同名标签（与新增标签逻辑一致）
        If colExistsId > 0 Then
            colTagId = colExistsId
            colTagIsNew = False
        Else
            On Error Resume Next
            ' 【CONN_MODE Stage B1】G3DB 路径：NextFreeIdG3 分配 + g3.Exec 参数化
            ' + 三态回查（g3.Exec 失败静默——探针实证）：按 ID 命中=新建；
            ' 未命中再按名称回查=重名复用；仍无=创建失败（colTagId=0 提示）
            Dim colNextId
            If g3Ready Then
                colNextId = NextFreeIdG3(g3, "tags", "doc_tags", "tags_id")
                g3.Exec "INSERT INTO tags (id, name, color) VALUES (?, ?, ?)", colNextId, colKw, colColor
                If Err.Number <> 0 Then Err.Clear
                Set rsCount = g3.Query("SELECT id FROM tags WHERE id=?", colNextId)
                If Not IsEmpty(rsCount) Then
                    If Not rsCount.EOF Then
                        colTagId = ValLng(rsCount("id") & "")
                        colTagIsNew = True
                    End If
                    rsCount.Close
                    Set rsCount = Nothing
                End If
                If colTagId = 0 Then
                    Set rsCount = Q("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
                    If Not rsCount.EOF Then
                        colTagId = ValLng(rsCount("id") & "")
                        colTagIsNew = False
                    End If
                    rsCount.Close
                    Set rsCount = Nothing
                End If
                On Error GoTo 0
            Else
                conn.Execute "INSERT INTO tags (id, name, color) VALUES (" & _
                             NextFreeId(conn, "tags", "doc_tags", "tags_id") & ", " & _
                             SqlStr(colKw) & ", " & SqlStr(colColor) & ")"
                If Err.Number <> 0 Then
                    ' 数据库唯一索引兜底（并发场景）：复用现有同名标签
                    On Error GoTo 0
                    Set rsCount = Q("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
                    If Not rsCount.EOF Then colTagId = ValLng(rsCount("id") & "")
                    rsCount.Close
                    Set rsCount = Nothing
                    colTagIsNew = False
                Else
                    On Error GoTo 0
                    ' 显式指定 ID 插入不会更新 LAST_INSERT_ID()，按名称回查新标签 ID
                    Set rsCount = Q("SELECT id FROM tags WHERE name=" & SqlStr(colKw))
                    If Not rsCount.EOF Then colTagId = ValLng(rsCount("id") & "")
                    rsCount.Close
                    Set rsCount = Nothing
                    colTagIsNew = True
                End If
            End If
        End If

        ' 2. 批量挂接匹配稿件（幂等：NOT IN 排除已挂接的稿件）
        If colTagId > 0 Then
            Set rsCount = Q("SELECT COUNT(*) AS cnt FROM doc_tags dt INNER JOIN doc d ON d.id = dt.doc_id" & _
                " WHERE dt.tags_id=" & colTagId & " AND " & colMatch)
            colAlreadyCnt = ValLng(rsCount("cnt") & "")
            rsCount.Close
            Set rsCount = Nothing
            ' INSERT...SELECT 目标表可出现在子查询中（MySQL 明确允许），
            ' NOT IN 先于写入求值，保证单语句原子完成去重挂接。
            ' 【CONN_MODE Stage B1】同一字面 SQL 双路下发（幂等语句无失败面；
            ' 挂接计数由执行前后 COUNT 差自校验）
            Dim colAttachSql
            colAttachSql = "INSERT INTO doc_tags (doc_id, tags_id) " & _
                "SELECT id, " & colTagId & " FROM doc " & _
                "WHERE " & colMatch & " " & _
                "AND id NOT IN (SELECT doc_id FROM doc_tags WHERE tags_id=" & colTagId & ")"
            If g3Ready Then
                g3.Exec colAttachSql
            Else
                conn.Execute colAttachSql
            End If
            colAttachCnt = matchedTotal - colAlreadyCnt
            If colAttachCnt < 0 Then colAttachCnt = 0
        Else
            colMsg = "标签创建失败，请重试"
        End If
    End If
End If

' —— 新媒用稿标记（编辑/管理员均可执行）：计数 / 提醒阈值 / 批量回填 ——
' 原为管理员专属（admin_migrate 板块五），现下放至本页：编辑不主动标记时，
' 未标记稿件长期积累并混入电视稿计分口径（计分仅统计 type=0），超过阈值
' 本页顶部即提醒。阈值存 site_settings KV 表（本页自适应补建，探测结果按
' 会话缓存），不写入 config/site.yaml.asp——避免多文件同步维护 yaml 模板，
' 也避免编辑权限触碰含数据库口令的配置文件。回填口径与迁移体检板块五一致。
Dim nmThreshold, nmUnmarked, nmTotal, nmType1, nmDone, nmMsg
Dim rsNm
nmThreshold = 35
nmUnmarked = 0
nmTotal = 0
nmType1 = 0
nmDone = False
nmMsg = ""

' site_settings KV 表自适应补建（CREATE IF NOT EXISTS 幂等；失败仅降级为只读默认阈值）。
' 【CONN_MODE Stage B1】G3DB 路径经 g3.Exec 下发 DDL（B1a 探针实证落库可靠），
' 补建结果以 INFORMATION_SCHEMA 回查确认——g3.Exec 失败静默，Err 判定不可靠
If IsEmpty(Session("NmSettingsReady")) Then
    Dim nmOk
    nmOk = False
    On Error Resume Next
    If g3Ready Then
        g3.Exec "CREATE TABLE IF NOT EXISTS site_settings (" & _
                "setting_key VARCHAR(50) PRIMARY KEY, setting_value VARCHAR(255) NOT NULL)" & _
                " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        If Err.Number <> 0 Then Err.Clear
        Set rsNm = Q("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
                     " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='site_settings'")
        If Not IsEmpty(rsNm) Then
            nmOk = (ValLng(rsNm("cnt") & "") > 0)
            rsNm.Close
            Set rsNm = Nothing
        End If
    Else
        conn.Execute "CREATE TABLE IF NOT EXISTS site_settings (" & _
                     "setting_key VARCHAR(50) PRIMARY KEY, setting_value VARCHAR(255) NOT NULL)" & _
                     " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        If Err.Number = 0 Then
            nmOk = True
        Else
            Err.Clear
        End If
    End If
    On Error GoTo 0
    Session("NmSettingsReady") = nmOk
End If

' 保存提醒阈值（act=nmthresh POST；1-999 整数合法，非法不改动）
If act = "nmthresh" Then
    Dim nmT
    nmT = Trim(Request.Form("threshold") & "")
    If nmT = "" Or Not IsNumeric(nmT) Or CLng(nmT) < 1 Or CLng(nmT) > 999 Then
        nmMsg = "提醒阈值须为 1-999 的整数"
    ElseIf Not Session("NmSettingsReady") Then
        nmMsg = "site_settings 表不可用，无法保存阈值"
    Else
        ' 【G3DB 迁移】阈值 UPSERT 参数化（值已 CLng 白名单化，PK UPSERT 无失败面）
        If g3Ready Then
            g3.Exec "INSERT INTO site_settings (setting_key, setting_value) VALUES ('newmedia_threshold', ?)" & _
                    " ON DUPLICATE KEY UPDATE setting_value=?", CLng(nmT), CLng(nmT)
        Else
            conn.Execute "INSERT INTO site_settings (setting_key, setting_value) VALUES ('newmedia_threshold', " & SqlStr(CLng(nmT)) & ")" & _
                         " ON DUPLICATE KEY UPDATE setting_value=" & SqlStr(CLng(nmT))
        End If
        nmThreshold = CLng(nmT)
        nmMsg = "OK"
    End If
End If

' 批量回填（act=docmark&go=1；幂等，单语句全量回填）
If act = "docmark" And Request.QueryString("go") = "1" Then
    ' 【G3DB 迁移】全量幂等 UPDATE（SQL 文本两路一致）
    If g3Ready Then
        g3.Exec "UPDATE doc SET type=IF(DocTitle LIKE '%【新媒用稿】%',1,0)"
    Else
        conn.Execute "UPDATE doc SET type=IF(DocTitle LIKE '%【新媒用稿】%',1,0)"
    End If
    nmDone = True
End If

' 读阈值 + 一次查询取三项统计（SUM 出 NULL 时 ValLng 兜底为 0）
If Session("NmSettingsReady") Then
    Set rsNm = Q("SELECT setting_value FROM site_settings WHERE setting_key='newmedia_threshold'")
    If Not rsNm.EOF Then
        If IsNumeric(rsNm("setting_value") & "") Then nmThreshold = CLng(rsNm("setting_value") & "")
    End If
    rsNm.Close
    Set rsNm = Nothing
End If
Set rsNm = Q("SELECT COUNT(*) AS cnt, COALESCE(SUM(type=1),0) AS nm," & _
                        " COALESCE(SUM(type=0 AND DocTitle LIKE '%【新媒用稿】%'),0) AS unmarked FROM doc")
nmTotal = ValLng(rsNm("cnt") & "")
nmType1 = ValLng(rsNm("nm") & "")
nmUnmarked = ValLng(rsNm("unmarked") & "")
rsNm.Close
Set rsNm = Nothing

' —— 检索与分页 ——
strWhere = ""
If kw <> "" Then strWhere = " WHERE t.name LIKE '%" & SqlLike(kw) & "%'"
strKwUrl = Server.URLEncode(kw)
pagerBase = "tags.asp?kw=" & strKwUrl & "&page="

pageNo = Request.QueryString("page")
If pageNo = "" Or Not IsNumeric(pageNo) Then
    pageNo = 1
Else
    pageNo = CLng(pageNo)
End If
If pageNo < 1 Then pageNo = 1

' 总数：仅需按名称过滤（LEFT JOIN 计数会因一稿多标签放大行数）
Set rsCount = Q("SELECT COUNT(*) AS cnt FROM tags" & Replace(strWhere, "t.name", "name"))
totalRecords = CLng(rsCount("cnt"))
rsCount.Close
Set rsCount = Nothing

totalPages = (totalRecords + PAGE_SIZE - 1) \ PAGE_SIZE
If totalPages < 1 Then totalPages = 1
If pageNo > totalPages Then pageNo = totalPages
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "标签管理" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">标签管理</h1>
    <div class="columns">
<% ' 管理中心侧栏仅管理员渲染：编辑在管理中心只有标签管理一个功能，
   ' 侧栏与页标题/导航重复显示无意义，隐藏后内容区占满整行 %>
<%If Session("jb") = "admin" Then%>
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
<%End If%>
      <div class="column">

    <form class="box" action="tags.asp" method="get" onsubmit="showPageLoading('正在搜索…');">
      <div class="field is-grouped">
        <div class="control">
          <input class="input" type="text" id="kw" name="kw" value="<%=Server.HTMLEncode(kw)%>" placeholder="按名称模糊查询" style="width:15rem;">
        </div>
        <div class="control"><button class="button is-link" type="submit">搜索</button></div>
        <%If kw <> "" Then%><div class="control"><a class="button is-light" href="tags.asp">清除条件</a></div><%End If%>
      </div>
    </form>

    <%If msg <> "" Then%>
    <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>

    <% ' 新增成功回执（act=add 重定向回全量列表时以 added 参数携带；块状 If，
       ' 勿改单行 Then/Else——引擎 2.3.22 单行双分支块栈缺陷） %>
    <%If Trim(Request.QueryString("added") & "") <> "" Then%>
    <div class="notification is-success is-light py-2">
      标签「<%=Server.HTMLEncode(Left(Trim(Request.QueryString("added") & ""), 50))%>」已创建。
    </div>
    <%End If%>

    <% ' 新媒稿件非侵入式提醒（非模态，不阻断页面操作）：未标记数超阈值即展示 %>
    <%If nmUnmarked > nmThreshold Then%>
    <div class="notification is-warning is-light py-2">
      <strong>新媒稿件提醒：</strong>当前有 <strong><%=nmUnmarked%></strong> 篇稿件标题含【新媒用稿】但仍标记为「电视」，已超过提醒阈值（<%=nmThreshold%> 篇）。未标记的新媒稿件会混入电视稿计分口径，建议在下方「新媒用稿标记」中一键回填。
    </div>
    <%End If%>

    <%If totalRecords > 0 Then%>
    <div class="table-container">
    <table class="table is-fullwidth is-striped is-hoverable is-narrow">
    <thead>
    <tr>
      <th>ID</th>
      <th>预览</th>
      <th>标签名称</th>
      <th>背景色</th>
      <th>使用稿件数</th>
      <th>操作</th>
    </tr>
    </thead>
    <tbody>
    <%
    ' LEFT JOIN 统计使用数；GROUP BY 保证一标签一行
    strSql = "SELECT t.id, t.name, t.color, COUNT(d.id) AS cnt" & _
             " FROM tags t LEFT JOIN doc_tags dt ON dt.tags_id = t.id" & _
             " LEFT JOIN doc d ON d.id = dt.doc_id" & _
             strWhere & _
             " GROUP BY t.id, t.name, t.color ORDER BY t.id ASC LIMIT " & ((pageNo - 1) * PAGE_SIZE) & ", " & PAGE_SIZE
    Set rs = Q(strSql)
    i = 0
    Do While i < PAGE_SIZE And Not rs.EOF
        cnt = CLng(rs("cnt") & "")   ' 先字符串化再转数字（原误写为 & "0"，导致统计值放大十倍）
    %>
    <form id="fsave<%=rs("id")%>" method="post" action="tags.asp?act=save&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>" onsubmit="showPageLoading('正在保存…');"></form>
    <tr>
      <td><%=rs("id")%></td>
      <td><%Response.Write "<span class=""tag"" style=""background:" & TagColor(rs("color")) & """>" & Server.HTMLEncode(rs("name") & "") & "</span>"%></td>
      <td><input form="fsave<%=rs("id")%>" class="input" type="text" name="name" maxlength="50" value="<%=Server.HTMLEncode(rs("name") & "")%>" style="width:12rem;"></td>
      <td><div class="select"><select form="fsave<%=rs("id")%>" name="color" onchange="document.getElementById('prev<%=rs("id")%>').style.background=this.value;">
    <%
            For i2 = 0 To UBound(palette)
                Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
                If UCase(TagColor(rs("color"))) = UCase(palette(i2)) Then Response.Write " selected"
                Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
            Next
    %>
      </select></div></td>
      <td><%If cnt = 0 Then%><span class="has-text-grey">未使用</span><%Else%><%=cnt%> 篇<%End If%></td>
      <td>
        <button form="fsave<%=rs("id")%>" class="button is-link is-light" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存</span></button>
        <a class="button is-danger is-light" href="tags.asp?act=del&amp;id=<%=rs("id")%>&amp;kw=<%=strKwUrl%>" data-confirm="确定删除该标签吗？所有稿件与它的关联将一并移除。" data-danger><span class="icon is-small"><i data-lucide="trash-2"></i></span><span>删除</span></a>
      </td>
    </tr>
    <%
        i = i + 1
        rs.MoveNext
    Loop
    rs.Close
    Set rs = Nothing
    ' 列表渲染完毕（其后为静态分页/表单）：释放连接
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    %>
    </tbody>
    </table>
    </div>

    <nav class="level">
      <div class="level-left"><div class="level-item"><span class="has-text-grey">合计 <%=totalRecords%> 个标签</span></div></div>
      <div class="level-right"><div class="buttons">
    <%
    ' 翻页控件与稿件管理页同规格（is-small），保持全站列表页一致
    If pageNo > 1 Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & "1"">首页</a><a class=""button is-small"" href=""" & pagerBase & (pageNo - 1) & """>上一页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>首页</button><button type=""button"" class=""button is-small"" disabled>上一页</button>"
    End If
    Response.Write "<input type=""text"" id=""pgnum"" class=""input is-small pgnum-w"" data-max=""" & totalPages & """ value=""" & pageNo & """ onkeydown=""if(event.keyCode===13){goPage('" & pagerBase & "');}"">"
    Response.Write "<span class=""button is-static is-small"">/ " & totalPages & " 页</span>"
    If pageNo < totalPages Then
        Response.Write "<a class=""button is-small"" href=""" & pagerBase & (pageNo + 1) & """>下一页</a><a class=""button is-small"" href=""" & pagerBase & totalPages & """>末页</a>"
    Else
        Response.Write "<button type=""button"" class=""button is-small"" disabled>下一页</button><button type=""button"" class=""button is-small"" disabled>末页</button>"
    End If
    Response.Write "<button type=""button"" class=""button is-small is-link"" onclick=""goPage('" & pagerBase & "')"">跳转</button>"
    %>
      </div></div></nav>
    <%Else%>
    <%
    ' 空态（与 notfound.asp 同款呈现）：连接此时已无用处，先行释放
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    conn.Close
    Set conn = Nothing
    %>
    <div class="box has-text-centered py-5 mt-5">
      <span class="icon is-large has-text-warning"><i data-lucide="tags"></i></span>
      <%If kw = "" Then%>
      <h2 class="title is-5 mt-3 mb-1">还没有任何标签</h2>
      <p class="help mb-0">使用下方「新增标签」创建第一个标签，可直接创建，也可搜索旧稿批量挂接。</p>
      <div class="buttons is-centered mt-4 mb-1">
        <button type="button" class="button is-link" onclick="var el=document.getElementById('name');if(el){el.scrollIntoView({behavior:'smooth',block:'center'});el.focus();}">
          <span class="icon is-small"><i data-lucide="plus"></i></span><span>新增标签</span>
        </button>
      </div>
      <%Else%>
      <h2 class="title is-5 mt-3 mb-1">没有符合条件的标签</h2>
      <p class="help mb-0">未找到名称含「<%=Server.HTMLEncode(kw)%>」的标签，可更换关键字或清除条件后重试。</p>
      <div class="buttons is-centered mt-4 mb-1">
        <a class="button is-link" href="tags.asp">
          <span class="icon is-small"><i data-lucide="filter-x"></i></span><span>清除条件</span>
        </a>
      </div>
      <%End If%>
    </div>
    <%End If%>

    <div class="box">
      <%If act = "colapply" And colMsg = "" And colTagId > 0 Then%>
      <div class="notification is-success is-light py-2">
        已<%If colTagIsNew Then%>创建新标签<%Else%>复用现有标签<%End If%>
        <span class="tag" style="background:<%=TagColor(colColor)%>"><%=Server.HTMLEncode(colKw)%></span>
        （ID=<%=colTagId%>），新挂接 <%=colAttachCnt%> 篇<%If colAlreadyCnt > 0 Then%>（另有 <%=colAlreadyCnt%> 篇此前已挂接，保持不变）<%End If%>。
      </div>
      <%End If%>
      <%If colMsg <> "" Then%>
      <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(colMsg)%></div>
      <%End If%>

      <% ' 新增标签与旧专栏标签化整合为一个表单、双动作按钮：
         ' 「增加」经 formaction 直接建标签；「搜索旧稿挂接」走 colsearch 预览流程 %>
      <form method="post" action="tags.asp?act=colsearch" onsubmit="showPageLoading('正在提交…');">
        <div class="field is-grouped is-align-items-center mb-0">
          <div class="control"><label class="label mb-0" for="name">新增标签</label></div>
          <div class="control"><input class="input" type="text" id="name" name="name" maxlength="50" placeholder="标签名称 / 旧专栏名称" style="width:15rem;" value="<%=Server.HTMLEncode(colKw)%>"></div>
          <div class="control"><span class="tag prev-add" id="prevAdd">预览</span></div>
          <div class="control"><div class="select"><select name="color" onchange="document.getElementById('prevAdd').style.background=this.value;">
    <%
    For i2 = 0 To UBound(palette)
        Response.Write "<option value=""" & palette(i2) & """ style=""background:" & palette(i2) & """"
        If i2 = 0 Then Response.Write " selected"
        Response.Write ">" & Server.HTMLEncode(paletteName(i2)) & "</option>"
    Next
    %>
          </select></div></div>
          <div class="control"><button class="button is-link" type="submit" formaction="tags.asp?act=add"><span class="icon is-small"><i data-lucide="plus"></i></span><span>增加</span></button></div>
          <div class="control"><button class="button" type="submit"><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>搜索旧稿挂接</span></button></div>
        </div>
        <p class="help mb-0 mt-2">「增加」直接创建标签；「搜索旧稿挂接」按名称在旧稿标题与正文全文中检索（双侧空白不敏感，正文剥离 HTML 标签），预览匹配样例后确认创建（或复用同名）标签并批量挂接——可借此快速建立专栏标签。删除标签会同时解除所有稿件与它的关联。</p>
      </form>

      <%If colShow And colKw <> "" Then%>
      <hr class="my-3">
      <p class="mb-2">
        为 <span class="tag" style="background:<%=TagColor(colColor)%>"><%=Server.HTMLEncode(colKw)%></span> 匹配到 <strong><%=matchedTotal%></strong> 篇旧稿。
        <%If colExistsId > 0 Then%>
        同名标签已存在：<span class="tag" style="background:#EAECEE">ID=<%=colExistsId%></span>，确认后将<strong>复用</strong>该标签挂接。
        <%Else%>
        确认后将创建新标签并批量挂接。
        <%End If%>
      </p>

      <form method="post" action="tags.asp?act=colsearch" class="mb-2" onsubmit="showPageLoading('正在搜索…');">
        <input type="hidden" name="name" value="<%=Server.HTMLEncode(colKw)%>">
        <input type="hidden" name="color" value="<%=Server.HTMLEncode(colColor)%>">
        <div class="field is-grouped is-align-items-center mb-0">
          <div class="control"><label class="label is-small mb-0">匹配方式</label></div>
          <div class="control"><label class="radio mb-0"><input type="radio" name="mode" value="marker"<%If colMode = "marker" Then%> checked<%End If%>> 仅匹配【专栏名】标记</label></div>
          <div class="control"><label class="radio mb-0"><input type="radio" name="mode" value="any"<%If colMode = "any" Then%> checked<%End If%>> 标题或正文含关键字</label></div>
          <div class="control"><button class="button is-small" type="submit">重新搜索</button></div>
        </div>
      </form>

      <div class="table-container">
      <table class="table is-fullwidth is-striped is-narrow">
        <thead><tr><th style="width:7em;">ID</th><th>标题样例（最新 30 条）</th><th style="width:7em;">命中位置</th></tr></thead>
        <tbody><%=sampleHtml%></tbody>
      </table>
      </div>

      <%If act = "colsearch" And matchedTotal > 0 Then%>
      <form method="post" action="tags.asp?act=colapply" data-confirm="确认为 <%=matchedTotal%> 篇匹配稿件<%If colExistsId > 0 Then%>复用<%Else%>创建<%End If%>标签并挂接？">
        <input type="hidden" name="name" value="<%=Server.HTMLEncode(colKw)%>">
        <input type="hidden" name="mode" value="<%=Server.HTMLEncode(colMode)%>">
        <input type="hidden" name="color" value="<%=Server.HTMLEncode(colColor)%>">
        <button class="button is-primary is-link" type="submit"><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>确认添加：建标签并挂接全部匹配稿件</span></button>
        <p class="help mb-0 mt-1">挂接前会自动排除已挂接的稿件；重复执行不会产生重复关联。</p>
      </form>
      <%End If%>
      <%End If%>
    </div>

    <div class="box">
      <h2 class="title is-6 mb-2">新媒用稿标记</h2>
      <%If nmDone Then%>
      <div class="notification is-success is-light py-2">回填已执行：标题含【新媒用稿】→ 新媒，否则 → 电视（幂等，可重复执行）。下方统计即最新状态。</div>
      <%End If%>
      <%If nmMsg <> "" Then%>
      <%If nmMsg = "OK" Then%>
      <div class="notification is-success is-light py-2">提醒阈值已保存。</div>
      <%Else%>
      <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(nmMsg)%></div>
      <%End If%>
      <%End If%>
      <p class="help mb-2">按稿件标题中的【新媒用稿】标记一键回填类型（含标记 → 新媒，无标记 → 电视），编辑与管理员均可执行，与迁移体检的口径一致。注意：无标记的手工指定类型会被覆盖为电视，执行前请确认。未标记数超过提醒阈值时，本页顶部会持续提示。</p>
      <div class="level mb-2">
        <div class="level-left"><div class="level-item"><span class="is-size-7">稿件总数 <strong><%=nmTotal%></strong>　　标题含【新媒用稿】且未标记 <strong<%If nmUnmarked > nmThreshold Then%> class="has-text-danger"<%End If%>><%=nmUnmarked%></strong>　　当前新媒 <strong><%=nmType1%></strong></span></div></div>
      </div>
      <div class="field is-grouped is-align-items-center mb-0">
        <div class="control"><label class="label is-small mb-0" for="nmThreshold">提醒阈值</label></div>
        <div class="control"><input class="input is-small" type="number" id="nmThreshold" name="threshold" min="1" max="999" value="<%=nmThreshold%>" style="width:6rem;" form="fnmThreshold"></div>
        <div class="control"><button class="button is-small" type="submit" form="fnmThreshold">保存阈值</button></div>
        <div class="control"><a class="button is-small is-primary is-link" href="tags.asp?act=docmark&amp;go=1" data-confirm="确认按【新媒用稿】标题标签回填全部稿件类型？含标记 → 新媒，无标记 → 电视（幂等，可重复执行；无标记的手工指定类型会被覆盖为电视）。"><span class="icon is-small"><i data-lucide="wand-2"></i></span><span>一键回填全部类型</span></a></div>
      </div>
      <form id="fnmThreshold" method="post" action="tags.asp?act=nmthresh"></form>
    </div>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->

</body>
</html>
