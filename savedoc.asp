<%@ Language=VBScript %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="./idalloc.asp"-->
<!--#include file="docplain.asp"-->
<%
' 保存稿件到数据库
' 编辑器为 WangEditor-Next：正文以 HTML 形式经普通表单提交，存入 doc.DocContent。
'
' 【SQL 转义避免机制（v2）】
' 之前的 ADODB.Command ? 参数化方案在本机旧版 MyODBC 驱动（连接串 Driver=MySQL，
' 3.51 系 ANSI 驱动）下无法正确绑定参数——带 ? 的 SQL 原文被直接下发 MySQL，
' 产生语法错误。故改用对本驱动确定可行的拼接方案，并以两道机制杜绝转义问题：
'   1. 所有文本值一律经 SqlStr() 统一转义并入参：
'      反斜杠 \ → \\（MySQL 的 \ 是转义字符，WangEditor HTML 中可能出现）、
'      单引号 ' → ''（引号加倍在 MySQL 任何 SQL 模式下均合法）、剔除 NUL；
'   2. 每个值由 SqlStr()/SqlInt() 恰好包一次引号，从结构上杜绝
'      手工拼引号时的配对失误（旧代码因此产生过游离引号导致 SQL 语法错误）。
Dim id, strSql, nextId, gjdataVal, errDesc

' 会话守卫：未登录（含会话过期）一律回登录页——既防未授权写入，
' 也避免过期提交把主记者落成 0；长稿撰写场景由 DocEdit 保活机制预防
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
Dim docTitle, docReporter, docGjdata, editorContent
Dim docStatus, docType
Dim docIdForTags, tagVals, k, tagIdVal
Dim rsOwnW, ownUidW, scoreOkW, strSqlOwn, rsMainW, mainUidW
Dim isEditorW, uidX, curList, newIds, keepDict, delIds, oldRs
Dim mainRepW, rsMainChk

' —— SQL 字面量安全化函数：本页所有写库值必须经此二者入参 ——
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")   ' MySQL 字符串中 \ 为转义字符，必须先行加倍
    t = Replace(t, "'", "''")   ' 单引号加倍（'' 在 MySQL 任何 sql_mode 下均合法）
    t = Replace(t, Chr(0), "") ' NUL 字节会截断 C 字符串层的 SQL
    SqlStr = "'" & t & "'"
End Function

Function SqlInt(ByVal v)
    If IsNumeric(v & "") And (v & "") <> "" Then
        SqlInt = CLng(v)
    Else
        SqlInt = 0
    End If
End Function

' ID 格式守卫：仅接受纯数字（1-9 位）；空参数返回 0（= 新建语义），
' 含字母等非法格式（如 1913k）或超长返回 -1，按「记录不存在」跳转 notfound 页，
' 绝不静默归零写入新稿（防篡改 URL 造成意外写入）。
' 【09-24 约束解除】VBScript.RegExp 为引擎原生（Go RE2），锚定模式
' ^[0-9]{1,9}$ 与原纯字符扫描逐边界等价（探针 12 例）
Function DocIdLng(ByVal s)
    Dim t, re
    t = Trim(s & "")
    DocIdLng = 0
    If t = "" Then Exit Function
    Set re = Server.CreateObject("VBScript.RegExp")
    re.Pattern = "^[0-9]{1,9}$"
    If re.Test(t) Then
        DocIdLng = CLng(t)
    Else
        DocIdLng = -1
    End If
    Set re = Nothing
End Function

' —— 标签三分类（tags.kind：1 平台 / 2 类型 / 3 专栏）——
' 本页未包含 docplain.asp（向既有页面新增 include 有引擎缓存风险），故自带轻量探测，
' 探测结果按 Session 缓存；列不存在时一切按旧行为（全部当专栏）写入，零风险降级。
Function TagKindOK()
    Dim rsTK, tkOk
    If IsEmpty(Session("TagKindColOk")) Then
        tkOk = False
        On Error Resume Next
        Set rsTK = Nothing
        If g3Ready Then Set rsTK = g3.Query("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
            " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='tags' AND COLUMN_NAME='kind'")
        If IsEmpty(rsTK) Then Set rsTK = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
            " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='tags' AND COLUMN_NAME='kind'")
        If Err.Number = 0 Then
            If Not rsTK.EOF Then tkOk = (CLng(rsTK("cnt") & "") > 0)
            rsTK.Close
            Set rsTK = Nothing
        End If
        Err.Clear
        On Error GoTo 0
        ' 只有成功才缓存（失败留空 → 下一请求重试）
        If tkOk Then Session("TagKindColOk") = True
    End If
    TagKindOK = (Session("TagKindColOk") = True)
End Function

' 待挂标签按分类过滤：平台标签忽略（派生自 doc.type，不落 doc_tags）、
' 类型标签单值（只保留提交顺序中的首个）、专栏标签多值全留；
' kind 列未就绪或未知 id 时保持原样（旧行为）
Function TagIdsFiltered(ByVal rawCsv)
    Dim parts, k, s, idSql, rsK, idMap, outS, typeDone, kn
    TagIdsFiltered = rawCsv
    If Not TagKindOK() Then Exit Function
    parts = Split(rawCsv & "", ",")
    idSql = ""
    For k = 0 To UBound(parts)
        s = Trim(parts(k))
        If s <> "" And IsNumeric(s) Then
            If idSql <> "" Then idSql = idSql & ","
            idSql = idSql & CLng(s)
        End If
    Next
    If idSql = "" Then Exit Function
    Set idMap = Server.CreateObject("Scripting.Dictionary")
    On Error Resume Next
    Set rsK = Nothing
    If g3Ready Then Set rsK = g3.Query("SELECT id, kind+0 AS kN FROM tags WHERE id IN (" & idSql & ")")
    If IsEmpty(rsK) Then Set rsK = conn.Execute("SELECT id, kind+0 AS kN FROM tags WHERE id IN (" & idSql & ")")
    If Err.Number = 0 Then
        Do While Not rsK.EOF
            idMap(CLng(rsK("id") & "")) = CLng(rsK("kN") & "")
            rsK.MoveNext
        Loop
        rsK.Close
        Set rsK = Nothing
    End If
    Err.Clear
    On Error GoTo 0
    outS = ""
    typeDone = False
    For k = 0 To UBound(parts)
        s = Trim(parts(k))
        If s <> "" And IsNumeric(s) Then
            kn = -1
            If idMap.Exists(CLng(s)) Then kn = idMap(CLng(s))
            If kn = 1 Then
                ' 平台标签：不落绑定表
            ElseIf kn = 2 Then
                If Not typeDone Then
                    typeDone = True
                    If outS <> "" Then outS = outS & ","
                    outS = outS & CLng(s)
                End If
            Else
                If outS <> "" Then outS = outS & ","
                outS = outS & CLng(s)
            End If
        End If
    Next
    TagIdsFiltered = outS
End Function

id = DocIdLng(Request.QueryString("id"))
If id = -1 Then
    conn.Close
    Set conn = Nothing
    Response.Redirect "notfound.asp?t=doc"
    Response.End
End If

conn.CommandTimeout = 120

' —— 读取表单：只做类型规范化；引号/反斜杠转义统一由 SqlStr() 负责 ——
' 文号（DocID）与栏目（lanmu）为其他部门用例，已停用，不再写入
docTitle     = Trim(Request.Form("DocTitle") & "")
' 标题空值守卫：正常表单 DocTitle 为必填（HTML required），服务端收到空标题
' 只可能是非常规提交——不做任何写入（新建不插垃圾行，修改不清空原稿标题），
' 直接回编辑页。放在所有写路径之前
If docTitle = "" Then
    conn.Close
    Set conn = Nothing
    If id > 0 Then
        Response.Redirect "DocEdit.asp?id=" & id
    Else
        Response.Redirect "DocEdit.asp"
    End If
    Response.End
End If
' —— 协作参数（feature/collab-edit）：baseVer 乐观锁基线 / forceVer 冲突覆盖 /
'     revDiff 修改痕迹（前端 diff-match-patch 生成的操作文本，控制符分隔）
Dim baseVerW, forceVerW, revDiffW, collabOkW
baseVerW = Trim(Request.Form("baseVer") & "")
' 【引擎规避 2.3.22】单行 If/Then/Else 会损坏编译器块栈（页面脚本级同样触发，
' 错误漂移至后继块内），一律改块状 If
If Not IsNumeric(baseVerW) Then
    baseVerW = "0"
Else
    baseVerW = CLng(baseVerW)
End If
forceVerW = Trim(Request.Form("forceVer") & "")
If Not IsNumeric(forceVerW) Then
    forceVerW = "0"
Else
    forceVerW = CLng(forceVerW)
End If
revDiffW = SanitizeRevDiff(Request.Form("revDiff") & "")
collabOkW = CollabReady()

' 主记者（上稿记者）= 提交人本人，服务端权威赋值：表单不再携带 Reporter，
' 规避篡改与缺字段提交把主记者清零（曾引发保存后列表显示「未知记者」）
docReporter  = Session("user_id") & ""
If Not IsNumeric(docReporter) Then docReporter = "0"
docGjdata    = DateNorm(Request.Form("gjdata") & "", "date")
' 播出时间校验【中价值组件盘点 · 日期】：DateNorm 严格守卫（docplain 共享
' 助手）——RegExp 形状 + 区间 + DateSerial 滚动三重校验，合法值规范化
' yyyy-mm-dd（含非零填充），非法/空返回空串走下方 NULL 分支。替代原
' IsDate 弱守卫（其接受 "09-03" 美式歧义解析与 "…… 08:00:00" 带时间
' 形式，直写 DATE 列有错年/截断风险）
' 稿件类型：type 0=标准稿件 1=新媒；
' 仅当表单携带 doctype 字段时才更新（缺省不动原值，防其他客户端提交时误重置）
' （兼容写法：不用 .Count 属性——AxonASP 对缺失字段取值后调用 .Count 会抛
'   "Object required"，与 IIS 行为不同；字段缺失与字段为空在此场景语义等价）
If Trim(Request.Form("doctype") & "") <> "" Then
    docType = Trim(Request.Form("doctype") & "")
    If docType <> "1" Then docType = "0"
Else
    docType = ""
End If
' HTML 正文不做 Trim；转义在拼接时经 SqlStr() 完成
editorContent = Request.Form("EditorContent") & ""

' 审稿状态：仅编辑/管理员提交时生效（记者表单无该字段，保持原状态不动）；
' status 0=未审 1=通过 2=不通过，modder 写当前登录用户ID，modtime 写操作日期（yyyy-mm-dd）
docStatus = Trim(Request.Form("status") & "")
If docStatus <> "0" And docStatus <> "1" And docStatus <> "2" Then docStatus = ""
If Session("jb") <> "bj" And Session("jb") <> "admin" Then docStatus = ""

' 记者绑定：权威数据在 doc_reporters（一稿多记，分别打分；score 十分制 0~10
' 可一位小数）。表单：repListCur=绑定 uid 清单、rep_<uid>=勾选。
' 记者绑定记者/编辑均可调整；评分已完全移出本页（统一在稿件计分页打分），
' 本页不写 score——伪造 ds_<uid> 字段亦无效果。
isEditorW = (Session("jb") = "bj" Or Session("jb") = "admin")

' 主记者改派（代传场景）：编辑代传时主记者会锁定为编辑本人，开放编辑/管理员
' 经表单 mainReporter 指定实际主记者（DocEdit 编辑页下拉）。
' 记者端提交一律忽略（无该字段，伪造也在角色门拦截）；0/缺字段=不改派。
mainRepW = Trim(Request.Form("mainReporter") & "")
If mainRepW = "" Or Not IsNumeric(mainRepW) Then
    mainRepW = "0"
Else
    mainRepW = CLng(mainRepW) & ""
    If CLng(mainRepW) <= 0 Then mainRepW = "0"
End If
If mainRepW <> "0" And Not isEditorW Then mainRepW = "0"

errDesc = ""

' —— 计分结构就绪探测（归属校验与绑定同步共用；结果缓存于 Session）——
scoreOkW = ScoreReady()

' —— 归属校验（写端）：记者仅能更新自己参与（绑定表）或自己上稿（主记者）的稿件 ——
If id <> 0 And Not isEditorW Then
    ownUidW = Session("user_id") & ""
    If Not IsNumeric(ownUidW) Then ownUidW = "0"
    If scoreOkW Then
        strSqlOwn = "SELECT COUNT(*) AS cnt FROM doc d WHERE d.id=" & SqlInt(id) &                     " AND (d.Reporter=" & SqlInt(ownUidW) &                     " OR EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id=" & SqlInt(ownUidW) & "))"
    Else
        ' 计分结构不可用时按主记者兜底判定
        strSqlOwn = "SELECT COUNT(*) AS cnt FROM doc WHERE id=" & SqlInt(id) & " AND Reporter=" & SqlInt(ownUidW)
    End If
    ' 【CONN_MODE Stage B1】归属校验读取走 G3DB（g3conn.asp），失败回退 ADODB
    Set rsOwnW = Nothing
    If g3Ready Then Set rsOwnW = g3.Query(strSqlOwn)
    If Not g3Ready Or IsEmpty(rsOwnW) Then Set rsOwnW = conn.Execute(strSqlOwn)
    If CLng(rsOwnW("cnt") & "") = 0 Then errDesc = "无权限修改该稿件：记者仅能编辑自己参与或上稿的稿件"
    rsOwnW.Close
    Set rsOwnW = Nothing
End If

' 主记者改派存在性校验：仅接受 oauser 现存用户；无效值回退为不改派
' （悬空主记者会让列表显示「未知记者」并使计分无归属）
If errDesc = "" And mainRepW <> "0" Then
    ' 【CONN_MODE Stage B1】改派校验读取走 G3DB，失败回退 ADODB
    Set rsMainChk = Nothing
    If g3Ready Then Set rsMainChk = g3.Query("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & SqlInt(mainRepW))
    If Not g3Ready Or IsEmpty(rsMainChk) Then Set rsMainChk = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE id=" & SqlInt(mainRepW))
    If CLng(rsMainChk("cnt") & "") = 0 Then mainRepW = "0"
    rsMainChk.Close
    Set rsMainChk = Nothing
End If

On Error Resume Next

If errDesc = "" Then
    ' —— 乐观锁冲突预检（两路共用，纯读走 ADODB conn；写在后面的事务/原路径）——
    ' 冲突页「以我的版本为准」提交带 forceVer=展示时版本，须当前版本仍相等才放行
    Dim curVerW, curTitleW, curContentW, needConflict, rsVerC
    curVerW = 0
    curTitleW = ""
    curContentW = ""
    needConflict = False
    If id <> 0 And collabOkW Then
        ' 【CONN_MODE Stage B1】冲突预检读取走 G3DB，失败回退 ADODB
        Set rsVerC = Nothing
        If g3Ready Then Set rsVerC = g3.Query("SELECT ver, DocTitle, DocContent FROM doc WHERE id=" & SqlInt(id))
        If Not g3Ready Or IsEmpty(rsVerC) Then Set rsVerC = conn.Execute("SELECT ver, DocTitle, DocContent FROM doc WHERE id=" & SqlInt(id))
        If Not rsVerC.EOF Then
            ' ver 列 NOT NULL：直接判空转数（切勿 &"0" 兜底——会把 "1" 拼成 "10"）
            ' 【引擎规避 2.3.22】块内单行 If/Then/Else 改块状（编译器块栈缺陷）
            If IsNumeric(rsVerC("ver") & "") Then
                curVerW = CLng(rsVerC("ver") & "")
            Else
                curVerW = 0
            End If
            curTitleW = rsVerC("DocTitle") & ""
            curContentW = rsVerC("DocContent") & ""
        End If
        rsVerC.Close
        Set rsVerC = Nothing
        If forceVerW > 0 Then
            If curVerW <> forceVerW Then needConflict = True
            baseVerW = curVerW
        ElseIf baseVerW > 0 And curVerW <> baseVerW Then
            needConflict = True
        End If
        If needConflict Then
            conn.Close
            Set conn = Nothing
            RenderConflictPage id, docTitle, editorContent, docGjdata, docType, docStatus, _
                Trim(Request.Form("repListCur") & ""), mainRepW, Trim(Request.Form("tagid") & ""), _
                curTitleW, curContentW, curVerW
            Response.End
        End If
    End If

    ' 【G3DB 迁移】写束（更新/新建 + 修订快照 + 锁释放 + 绑定同步 + 标签）整体
    ' 入 G3DB 事务——任一环节失败 Rollback，杜绝「doc 已更新而标签/绑定失败」
    ' 的半截状态；G3DB 不可用时回退 ADODB 原路径（逐字保留，见下方 Else 分支）。
    ' 事务内复核版本必须用 txW.Query——未提交写入对其他连接（含 ADODB conn）不可见
    ' （tx.Execute 别名不存在且为静默无操作——2026-09-24 探针实证，禁用）
    Dim txW, txOk
    txOk = False
    If g3Ready Then
        Set txW = g3.Begin()
        If Not IsEmpty(txW) Then txOk = True
        If Err.Number <> 0 Then Err.Clear
    End If

    If txOk Then
        ' ============ G3DB 事务路径 ============
        If id <> 0 Then
            ' 更新（播出时间留空/非法时不更新该列，保留数据库原值）
            ' 主记者（Reporter）：仅编辑/管理员提交且通过存在性校验的 mainReporter 才改写；
            ' 记者端与缺字段提交一律不动原值，历史清零行由绑定同步的自愈逻辑回填
            strSql = "UPDATE doc SET DocTitle=" & SqlStr(docTitle)
            If mainRepW <> "0" Then strSql = strSql & ", Reporter=" & SqlInt(mainRepW)
            If docGjdata <> "" Then strSql = strSql & ", gjdata=" & SqlStr(docGjdata)
            strSql = strSql & ", DocContent=" & SqlStr(editorContent)
            If docType <> "" Then strSql = strSql & ", type=" & SqlInt(docType)
            If docStatus <> "" Then
                strSql = strSql & ", status=" & docStatus & ", modder=" & SqlInt(Session("user_id")) & ", modtime=" & SqlStr(Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2))
            End If
            ' 乐观锁：协作层就绪且带基线版本时，仅当版本未被他人推进才执行更新
            If collabOkW And baseVerW > 0 Then
                strSql = strSql & ", ver = ver + 1 WHERE id=? AND ver=?"
                txW.Exec strSql, id, baseVerW
            Else
                strSql = strSql & " WHERE id=?"
                txW.Exec strSql, id
            End If

            ' —— 协作收尾：版本确认 + 修改痕迹快照 + 解除本人编辑锁 ——
            ' ver = baseVer+1 才算本人写入成功，否则回滚并转冲突页（绝无半截覆盖）
            Dim okVerW, rsVerC2
            If collabOkW And baseVerW > 0 Then
                okVerW = False
                Set rsVerC2 = txW.Query("SELECT ver, DocTitle, DocContent FROM doc WHERE id=?", id)
                If Not IsEmpty(rsVerC2) Then
                    If Not rsVerC2.EOF Then
                        If IsNumeric(rsVerC2("ver") & "") Then
                            If CLng(rsVerC2("ver") & "") = baseVerW + 1 Then
                                okVerW = True
                            Else
                                curVerW = CLng(rsVerC2("ver") & "")
                                curTitleW = rsVerC2("DocTitle") & ""
                                curContentW = rsVerC2("DocContent") & ""
                            End If
                        End If
                    End If
                    rsVerC2.Close
                    Set rsVerC2 = Nothing
                End If
                If Not okVerW Then
                    txW.Rollback
                    Set txW = Nothing
                    g3.Close
                    Set g3 = Nothing
                    conn.Close
                    Set conn = Nothing
                    RenderConflictPage id, docTitle, editorContent, docGjdata, docType, docStatus, _
                        Trim(Request.Form("repListCur") & ""), mainRepW, Trim(Request.Form("tagid") & ""), _
                        curTitleW, curContentW, curVerW
                    Response.End
                End If
                ' 版本快照（失败不阻断保存）。仅当文本内容确有增删（含 D/I 操作）
                ' 才落记录——纯样式调整不创建修改记录，避免噪音版本
                If RevDiffHasTextChange(revDiffW) Then
                    txW.Exec "INSERT INTO doc_revisions (doc_id, ver, editor_id, editor_name, edit_time, diff_html, content) VALUES (?, ?, ?, ?, NOW(), ?, ?)", id, baseVerW + 1, SqlInt(Session("user_id")), Session("user") & "", revDiffW, editorContent
                    If Err.Number <> 0 Then Err.Clear
                End If
                txW.Exec "DELETE FROM doc_edit_locks WHERE doc_id=? AND user_id=?", id, SqlInt(Session("user_id"))
                If Err.Number <> 0 Then Err.Clear
            End If

            ' —— 记者绑定同步：记者/编辑均可调整合作记者，分值仅编辑/管理员可写 ——
            ' repListCur 为空时跳过（未提供绑定信息的提交不清空既有绑定）
            If scoreOkW Then
                Set keepDict = Server.CreateObject("Scripting.Dictionary")
                curList = Trim(Request.Form("repListCur") & "")
                If curList <> "" Then
                    newIds = Split(curList, ",")
                    For k = 0 To UBound(newIds)
                        If IsNumeric(newIds(k)) Then
                            If CLng(newIds(k)) > 0 Then keepDict(CLng(newIds(k))) = True
                        End If
                    Next
                End If
                ' 主记者强制保留（上稿记者始终绑定、不可解绑；经 oauser 校验）
                Set rsMainW = txW.Query("SELECT d.Reporter FROM doc d INNER JOIN oauser u ON u.id = d.Reporter WHERE d.id=?", id)
                If Not IsEmpty(rsMainW) Then
                    If Not rsMainW.EOF Then
                        mainUidW = CLng(rsMainW("Reporter") & "")
                        If mainUidW > 0 Then keepDict(mainUidW) = True
                    End If
                    rsMainW.Close
                    Set rsMainW = Nothing
                End If
                If keepDict.Count > 0 Then
                ' 删除未保留的旧绑定（关联分数随行删除）
                delIds = ""
                Set oldRs = txW.Query("SELECT user_id FROM doc_reporters WHERE doc_id=?", id)
                If Not IsEmpty(oldRs) Then
                    Do While Not oldRs.EOF
                        uidX = CLng(oldRs("user_id") & "")
                        If Not keepDict.Exists(uidX) Then
                            If delIds <> "" Then delIds = delIds & ","
                            delIds = delIds & uidX
                        End If
                        oldRs.MoveNext
                    Loop
                    oldRs.Close
                    Set oldRs = Nothing
                End If
                If delIds <> "" Then
                    txW.Exec "DELETE FROM doc_reporters WHERE doc_id=? AND user_id IN (" & delIds & ")", id
                    If Err.Number <> 0 Then Err.Clear
                End If
                ' 逐绑定 UPSERT：仅维护绑定关系——评分已完全交由稿件计分页；
                ' 新增绑定落 NULL，已存在绑定经 ON DUPLICATE 保留原分值
                For Each uidX In keepDict.Keys
                    txW.Exec "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (?, ?, NULL)" & _
                             " ON DUPLICATE KEY UPDATE user_id = user_id", id, uidX
                    If Err.Number <> 0 Then Err.Clear
                Next
                End If   ' keepDict.Count > 0（有保留名单时才做绑定差异同步）
                ' 主记者自愈：历史缺陷曾把 Reporter 清零。仅在主记者缺失且有绑定数据时回填
                txW.Exec "UPDATE doc SET Reporter = (SELECT MIN(user_id) FROM doc_reporters WHERE doc_id=?)" & _
                         " WHERE id=? AND (Reporter IS NULL OR Reporter = 0)" & _
                         " AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=?)", id, id, id
                If Err.Number <> 0 Then Err.Clear
            End If       ' If scoreOkW
        Else
            ' doc.id 现为 AUTO_INCREMENT，但保留 NextFreeId 显式分配（ID 断层复用；
            ' 【CONN_MODE Stage B1】G3DB 分支内经 NextFreeIdG3 分配——同一 SQL 经
            ' g3.Query 下发，事务外语义与原版一致；失败返回 0 触发自增兜底）
            nextId = NextFreeIdG3(g3, "doc", "", "")

            ' ID 自愈防污：复用的断层 ID 若有旧稿遗留子表数据，直接清遗留
            ' （失败不阻断保存；均在事务内，整体原子）
            txW.Exec "DELETE FROM doc_revisions WHERE doc_id=?", nextId
            If Err.Number <> 0 Then Err.Clear
            txW.Exec "DELETE FROM doc_edit_locks WHERE doc_id=?", nextId
            If Err.Number <> 0 Then Err.Clear
            txW.Exec "DELETE FROM doc_reporters WHERE doc_id=?", nextId
            If Err.Number <> 0 Then Err.Clear

            ' 新建：播出时间留空时写入 NULL
            If docGjdata = "" Then
                gjdataVal = "NULL"
            Else
                gjdataVal = SqlStr(docGjdata)
            End If

            ' 新建稿件审稿状态：编辑/管理员提交时尊重属性面板所选状态；
            ' 选定状态时同步写 modder/modtime；稿件类型取表单单选（默认标准 type=0）
            If docType = "" Then docType = "0"
            ' 编辑代传：提交时已指定实际主记者则以其入库（否则默认提交人本人）
            If mainRepW <> "0" Then docReporter = mainRepW
            If docStatus <> "" Then
                strSql = "INSERT INTO doc (id, DocTitle, Docdata, Reporter, gjdata, DocContent, status, type, modder, modtime) VALUES (" & SqlInt(nextId) & ", " & SqlStr(docTitle) & ", Now(), " & SqlInt(docReporter) & ", " & gjdataVal & ", " & SqlStr(editorContent) & ", " & docStatus & ", " & SqlInt(docType) & ", " & SqlInt(Session("user_id")) & ", " & SqlStr(Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)) & ")"
            Else
                strSql = "INSERT INTO doc (id, DocTitle, Docdata, Reporter, gjdata, DocContent, status, type) VALUES (" & SqlInt(nextId) & ", " & SqlStr(docTitle) & ", Now(), " & SqlInt(docReporter) & ", " & gjdataVal & ", " & SqlStr(editorContent) & ", 0, " & SqlInt(docType) & ")"
            End If
            txW.Exec strSql

            ' 新建稿件默认绑定登记记者（主记者=上稿记者，计分与归属按绑定表判定）
            If scoreOkW And SqlInt(docReporter) > 0 Then
                txW.Exec "INSERT INTO doc_reporters (doc_id, user_id) VALUES (?, ?)" & _
                         " ON DUPLICATE KEY UPDATE user_id = user_id", nextId, SqlInt(docReporter)
                If Err.Number <> 0 Then Err.Clear
            End If
        End If

        ' —— 标签同步：doc_tags 先删后插（写入成功时执行，本事务已保证主写成功）——
        If id <> 0 Then
            docIdForTags = id
        Else
            docIdForTags = nextId
        End If
        txW.Exec "DELETE FROM doc_tags WHERE doc_id=?", docIdForTags
        ' 分类过滤：平台忽略 / 类型单值 / 专栏多值（kind 列未就绪时原样返回）
        tagVals = Split(TagIdsFiltered(Request.Form("tagid") & ""), ",")
        For k = 0 To UBound(tagVals)
            tagIdVal = Trim(tagVals(k))
            If tagIdVal <> "" And IsNumeric(tagIdVal) Then
                txW.Exec "INSERT INTO doc_tags (doc_id, tags_id) VALUES (?, ?)", docIdForTags, CLng(tagIdVal)
            End If
        Next

        If Err.Number <> 0 Then
            errDesc = Err.Description
            Err.Clear
            txW.Rollback
        Else
            txW.Commit
        End If
        Set txW = Nothing
    Else
        ' ============ ADODB 原路径（G3DB 不可用时的逐字回退）============
        If id <> 0 Then
            ' 更新（播出时间留空/非法时不更新该列，保留数据库原值）
            strSql = "UPDATE doc SET DocTitle=" & SqlStr(docTitle)
            If mainRepW <> "0" Then strSql = strSql & ", Reporter=" & SqlInt(mainRepW)
            If docGjdata <> "" Then strSql = strSql & ", gjdata=" & SqlStr(docGjdata)
            strSql = strSql & ", DocContent=" & SqlStr(editorContent)
            If docType <> "" Then strSql = strSql & ", type=" & SqlInt(docType)
            If docStatus <> "" Then
                strSql = strSql & ", status=" & docStatus & ", modder=" & SqlInt(Session("user_id")) & ", modtime=" & SqlStr(Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2))
            End If
            If collabOkW And baseVerW > 0 Then
                strSql = strSql & ", ver = ver + 1 WHERE id=" & SqlInt(id) & " AND ver=" & SqlInt(baseVerW)
            Else
                strSql = strSql & " WHERE id=" & SqlInt(id)
            End If
            conn.Execute strSql

            Dim okVerA, rsVerA
            If collabOkW And baseVerW > 0 Then
                okVerA = False
                Set rsVerA = conn.Execute("SELECT ver, DocTitle, DocContent FROM doc WHERE id=" & SqlInt(id))
                If Not rsVerA.EOF Then
                    If IsNumeric(rsVerA("ver") & "") Then
                        If CLng(rsVerA("ver") & "") = baseVerW + 1 Then
                            okVerA = True
                        Else
                            curVerW = CLng(rsVerA("ver") & "")
                            curTitleW = rsVerA("DocTitle") & ""
                            curContentW = rsVerA("DocContent") & ""
                        End If
                    End If
                End If
                rsVerA.Close
                Set rsVerA = Nothing
                If Not okVerA Then
                    conn.Close
                    Set conn = Nothing
                    RenderConflictPage id, docTitle, editorContent, docGjdata, docType, docStatus, _
                        Trim(Request.Form("repListCur") & ""), mainRepW, Trim(Request.Form("tagid") & ""), _
                        curTitleW, curContentW, curVerW
                    Response.End
                End If
                If RevDiffHasTextChange(revDiffW) Then
                    conn.Execute "INSERT INTO doc_revisions (doc_id, ver, editor_id, editor_name, edit_time, diff_html, content) VALUES (" & SqlInt(id) & ", " & SqlInt(baseVerW + 1) & ", " & SqlInt(Session("user_id")) & ", " & SqlStr(Session("user") & "") & ", NOW(), " & SqlStr(revDiffW) & ", " & SqlStr(editorContent) & ")"
                    If Err.Number <> 0 Then Err.Clear
                End If
                conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & SqlInt(id) & " AND user_id=" & SqlInt(Session("user_id"))
                If Err.Number <> 0 Then Err.Clear
            End If

            If scoreOkW Then
                Set keepDict = Server.CreateObject("Scripting.Dictionary")
                curList = Trim(Request.Form("repListCur") & "")
                If curList <> "" Then
                    newIds = Split(curList, ",")
                    For k = 0 To UBound(newIds)
                        If IsNumeric(newIds(k)) Then
                            If CLng(newIds(k)) > 0 Then keepDict(CLng(newIds(k))) = True
                        End If
                    Next
                End If
                Set rsMainW = conn.Execute("SELECT d.Reporter FROM doc d INNER JOIN oauser u ON u.id = d.Reporter WHERE d.id=" & SqlInt(id))
                If Not rsMainW.EOF Then
                    mainUidW = CLng(rsMainW("Reporter") & "")
                    If mainUidW > 0 Then keepDict(mainUidW) = True
                End If
                rsMainW.Close
                Set rsMainW = Nothing
                If keepDict.Count > 0 Then
                delIds = ""
                Set oldRs = conn.Execute("SELECT user_id FROM doc_reporters WHERE doc_id=" & SqlInt(id))
                Do While Not oldRs.EOF
                    uidX = CLng(oldRs("user_id") & "")
                    If Not keepDict.Exists(uidX) Then
                        If delIds <> "" Then delIds = delIds & ","
                        delIds = delIds & uidX
                    End If
                    oldRs.MoveNext
                Loop
                oldRs.Close
                Set oldRs = Nothing
                If delIds <> "" Then
                    conn.Execute "DELETE FROM doc_reporters WHERE doc_id=" & SqlInt(id) & " AND user_id IN (" & delIds & ")"
                    If Err.Number <> 0 Then Err.Clear
                End If
                For Each uidX In keepDict.Keys
                    conn.Execute "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (" & SqlInt(id) & ", " & uidX & ", NULL)" & " ON DUPLICATE KEY UPDATE user_id = user_id"
                    If Err.Number <> 0 Then Err.Clear
                Next
                End If
                conn.Execute "UPDATE doc SET Reporter = (SELECT MIN(user_id) FROM doc_reporters WHERE doc_id=" & SqlInt(id) & ")" & " WHERE id=" & SqlInt(id) & " AND (Reporter IS NULL OR Reporter = 0)" & " AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=" & SqlInt(id) & ")"
                If Err.Number <> 0 Then Err.Clear
            End If       ' If scoreOkW
        Else
            nextId = NextFreeId(conn, "doc", "", "")

            conn.Execute "DELETE FROM doc_revisions WHERE doc_id=" & SqlInt(nextId)
            If Err.Number <> 0 Then Err.Clear
            conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & SqlInt(nextId)
            If Err.Number <> 0 Then Err.Clear
            conn.Execute "DELETE FROM doc_reporters WHERE doc_id=" & SqlInt(nextId)
            If Err.Number <> 0 Then Err.Clear

            If docGjdata = "" Then
                gjdataVal = "NULL"
            Else
                gjdataVal = SqlStr(docGjdata)
            End If

            If docType = "" Then docType = "0"
            If mainRepW <> "0" Then docReporter = mainRepW
            If docStatus <> "" Then
                strSql = "INSERT INTO doc (id, DocTitle, Docdata, Reporter, gjdata, DocContent, status, type, modder, modtime) VALUES (" & SqlInt(nextId) & ", " & SqlStr(docTitle) & ", Now(), " & SqlInt(docReporter) & ", " & gjdataVal & ", " & SqlStr(editorContent) & ", " & docStatus & ", " & SqlInt(docType) & ", " & SqlInt(Session("user_id")) & ", " & SqlStr(Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2)) & ")"
            Else
                strSql = "INSERT INTO doc (id, DocTitle, Docdata, Reporter, gjdata, DocContent, status, type) VALUES (" & SqlInt(nextId) & ", " & SqlStr(docTitle) & ", Now(), " & SqlInt(docReporter) & ", " & gjdataVal & ", " & SqlStr(editorContent) & ", 0, " & SqlInt(docType) & ")"
            End If
            conn.Execute strSql

            If scoreOkW And SqlInt(docReporter) > 0 Then
                conn.Execute "INSERT INTO doc_reporters (doc_id, user_id) VALUES (" & SqlInt(nextId) & ", " & SqlInt(docReporter) & ")" & " ON DUPLICATE KEY UPDATE user_id = user_id"
                If Err.Number <> 0 Then Err.Clear
            End If
        End If

        ' —— 标签同步（原路径）——
        If id <> 0 Then
            docIdForTags = id
        Else
            docIdForTags = nextId
        End If
        conn.Execute "DELETE FROM doc_tags WHERE doc_id=" & SqlInt(docIdForTags)
        ' 分类过滤：平台忽略 / 类型单值 / 专栏多值（kind 列未就绪时原样返回）
        tagVals = Split(TagIdsFiltered(Request.Form("tagid") & ""), ",")
        For k = 0 To UBound(tagVals)
            tagIdVal = Trim(tagVals(k))
            If tagIdVal <> "" And IsNumeric(tagIdVal) Then
                conn.Execute "INSERT INTO doc_tags (doc_id, tags_id) VALUES (" & SqlInt(docIdForTags) & ", " & CLng(tagIdVal) & ")"
            End If
        Next
    End If
End If

If Err.Number <> 0 Then errDesc = Err.Description
On Error GoTo 0

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing

' —— 写入失败：给出可返回编辑页（保留已填内容）的错误提示，而非裸 SQL 报错 ——
If errDesc <> "" Then
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "保存失败" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-danger">
      <div class="message-header">保存失败</div>
      <div class="message-body">稿件写入数据库时发生错误，内容尚未保存。<br><span class="is-size-7 has-text-grey"><%=Server.HTMLEncode(errDesc)%></span></div>
    </div>
    <div class="buttons">
      <button class="button" onclick="window.history.back();">返回编辑（保留已填内容）</button>
      <a class="button is-light" href="gjgl.asp">返回列表</a>
    </div>
  </div>
</section>
<!--#include file="pagefoot.asp"-->
</body>
</html>
<%
    Response.End
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "保存成功" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-success">
      <div class="message-header">保存成功</div>
      <div class="message-body">稿件已写入数据库，正在返回稿件列表……</div>
    </div>
  </div>
</section>
<!--#include file="pagefoot.asp"-->
<script src="js/savedoc.js?v=20261019"></script>
</body>
</html>
<%
' —— 冲突解决页（feature/collab-edit）：他人在编辑期间已保存新版本时呈现 ——
' 展示最新标题/正文与本次提交的差异（前端 dmp 渲染，del/ins 高亮），
' 两个动作：「以我的版本为准覆盖保存」（forceVer 锁定展示时版本，服务端
' 二次校验版本未再推进）与「放弃本次修改」（回编辑页载入最新版）。
' 原表单附带字段（播出时间/类型/审稿/绑定/标签）全部原样回传，覆盖保存
' 不会丢失这些维度。
Sub RenderConflictPage(ByVal cId, ByVal myTitle, ByVal myContent, ByVal myGjdata, _
                       ByVal myType, ByVal myStatus, ByVal repList, ByVal mainRep, ByVal tagList, _
                       ByVal curTitle, ByVal curContent, ByVal curVer)
    On Error GoTo 0
    pageTitle = "保存冲突"
    Dim myTitleDiff, myContentFlag
    myTitleDiff = (Trim(myTitle) <> Trim(curTitle))
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "保存冲突" %>
<!--#include file="pagehead.asp"-->
<link rel="stylesheet" href="css/revdiff.css?v=20261001">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-warning">
      <div class="message-header">保存冲突 · 检测到他人先保存了新版本</div>
      <div class="message-body">
        您编辑期间，其他用户已保存过该稿件（当前版本 v<%=curVer%>）。您的修改<b>未被写入</b>，
        可对照下方差异后选择处理方式。
      </div>
    </div>

    <div class="box">
      <h2 class="title is-6 mb-2">标题对照</h2>
      <p class="is-size-6 mb-1"><span class="has-text-weight-bold">最新：</span><%=Server.HTMLEncode(curTitle)%></p>
      <p class="is-size-6 mb-0"><span class="has-text-weight-bold">我的：</span><%=Server.HTMLEncode(myTitle)%><%If Not myTitleDiff Then%><span class="tag is-light ml-1">相同</span><%End If%></p>
    </div>

    <div class="box">
      <h2 class="title is-6 mb-2">正文差异（<span class="has-text-success">绿色为我的版本新增</span> / <span class="has-text-danger">红色删除线为最新版有而我的版本没有</span>）</h2>
      <div id="confDiff" class="rev-diff">正在生成差异对照……</div>
    </div>

    <form id="confForm" method="post" action="savedoc.asp?id=<%=cId%>">
      <input type="hidden" name="DocTitle" value="<%=Server.HTMLEncode(myTitle)%>">
      <input type="hidden" name="EditorContent" value="<%=Server.HTMLEncode(myContent)%>">
      <input type="hidden" name="gjdata" value="<%=Server.HTMLEncode(myGjdata)%>">
      <input type="hidden" name="doctype" value="<%=Server.HTMLEncode(myType)%>">
      <input type="hidden" name="status" value="<%=Server.HTMLEncode(myStatus)%>">
      <input type="hidden" name="repListCur" value="<%=Server.HTMLEncode(repList)%>">
      <input type="hidden" name="mainReporter" value="<%=Server.HTMLEncode(mainRep)%>">
      <input type="hidden" name="tagid" value="<%=Server.HTMLEncode(tagList)%>">
      <input type="hidden" name="baseVer" value="<%=curVer%>">
      <input type="hidden" name="forceVer" value="<%=curVer%>">
      <input type="hidden" name="RevDiff" id="RevDiff" value="">
      <div class="buttons">
        <button class="button is-danger" type="submit">以我的版本为准覆盖保存（v<%=curVer%> → v<%=curVer + 1%>）</button>
        <a class="button" href="DocEdit.asp?id=<%=cId%>">放弃本次修改（载入最新版）</a>
        <a class="button is-light" href="gjgl.asp">返回列表</a>
      </div>
    </form>
  </div>
</section>
<textarea id="cvLatest" hidden><%=Server.HTMLEncode(curContent)%></textarea>
<textarea id="cvMine" hidden><%=Server.HTMLEncode(myContent)%></textarea>
<script src="vendor/dmp/diff_match_patch.js"></script>
<script src="js/revdiff.js?v=20261019"></script>
<script>
(function () {
  'use strict';
  var latest = document.getElementById('cvLatest').value;
  var mine = document.getElementById('cvMine').value;
  var d = makeRevDiff(latest, mine);
  document.getElementById('confDiff').innerHTML = renderRevDiffHtml(d) || '（正文无差异，仅标题不同）';
  document.getElementById('confForm').addEventListener('submit', function () {
    document.getElementById('RevDiff').value = makeRevDiff(latest, mine);
  });
})();
</script>
<!--#include file="pagefoot.asp"-->
</body>
</html>
<%
End Sub
%>
