<%@ Language=VBScript CodePage=65001 %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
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
'       doc.status/type/modder/modtime 列（补列后空值规范化：type→0 电视、
'       status→0 未审，modder/modtime 留空待审稿流程写入）；
'   二、数据转换（原子 INSERT...SELECT + NOT EXISTS / NOT EXISTS 去重防重）：
'       1. 悬空绑定清理：doc_reporters 中指向不存在稿件/用户的行；
'       2. 主记者绑定补全：稿件 Reporter 有效且绑定表缺该行 → 补绑定行；
'       3. 主记者自愈：Reporter 为 NULL/0/悬空且存在绑定的稿件 → 回填首记者
'          （比 savedoc.asp 保存时自愈多覆盖「悬空」形态，仅维护端执行）；
'       4. 新补列空值规范化（并入步骤一）。
' 未转换即退出（仅体检）无任何写库动作；探测 SQL 的表/列名均为代码常量，无注入面。
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "migrate"

Dim act
act = Request.QueryString("act") & ""

' 数值安全转换：NULL/空串回退 0，杜绝 CLng("") 抛 Type Mismatch（与 fix_doctype 一致）
Function ValLng(ByVal v)
    If IsArray(v) Then
        ValLng = 0
        Exit Function
    End If
    v = Trim(v & "")
    If IsNumeric(v) Then ValLng = CLng(v) Else ValLng = 0
End Function

' 结构探测（表/列名为本页代码常量）：COUNT(*) 形式，驱动下返回可靠数值
Function HasCol(ByVal tbl, ByVal col)
    Dim r
    HasCol = False
    Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                         " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" & tbl & "'" & _
                         " AND COLUMN_NAME = '" & col & "'")
    HasCol = (ValLng(r("cnt") & "") > 0)
    r.Close
    Set r = Nothing
End Function

Function HasTbl(ByVal tbl)
    Dim r
    HasTbl = False
    Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES" & _
                         " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '" & tbl & "'")
    HasTbl = (ValLng(r("cnt") & "") > 0)
    r.Close
    Set r = Nothing
End Function

' ================= 结构体检（页面级状态，ProbeStruct 填充） =================
Dim stDocPlain, stRepTbl, stStatus, stType, stModder, stModtime, stTags, stDocTags, structErr
Dim stStatusGrpOk, stStatusGrpMiss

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
    Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc")
    dTotal = ValLng(r("cnt") & "")
    r.Close
    Set r = Nothing
    ' 主记者有效 / 缺失或悬空（NULL、0、指向已删除用户）
    Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc d WHERE d.Reporter IS NOT NULL AND d.Reporter <> 0" & _
                         " AND EXISTS (SELECT 1 FROM oauser u WHERE u.id = d.Reporter)")
    dRepOk = ValLng(r("cnt") & "")
    r.Close
    Set r = Nothing
    dRepBad = dTotal - dRepOk
    If repReady Then
        ' 绑定行总数 / 悬空绑定（指向不存在稿件或用户）
        Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc_reporters")
        dBindRows = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc_reporters dr" & _
                             " WHERE NOT EXISTS (SELECT 1 FROM doc d WHERE d.id = dr.doc_id)" & _
                             " OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id = dr.user_id)")
        dBindOrphan = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        ' 主记者有效但绑定表缺该行的稿件（转换将补绑定）
        Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc d" & _
                             " INNER JOIN oauser u ON u.id = d.Reporter" & _
                             " WHERE d.Reporter > 0" & _
                             " AND NOT EXISTS (SELECT 1 FROM doc_reporters dr WHERE dr.doc_id = d.id AND dr.user_id = d.Reporter)")
        dBindMissing = ValLng(r("cnt") & "")
        r.Close
        Set r = Nothing
        ' 主记者缺失/悬空且存在绑定的稿件（转换可自愈回填首记者）
        Set r = conn.Execute("SELECT COUNT(*) AS cnt FROM doc d" & _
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
    If cond Then IIf = a Else IIf = b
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
Dim createdList, convOrphan, convBind, convHeal, convErr, convDone, stillWarn
createdList = ""
convOrphan = -1        ' -1 = 未执行（表未就绪等原因跳过）
convBind = -1
convHeal = -1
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
        conn.Execute "ALTER TABLE doc ADD COLUMN status bigint NULL"
        If Err.Number = 0 Then
            createdList = createdList & "status|"
            conn.Execute "UPDATE doc SET status = 0 WHERE status IS NULL"   ' 规范化为「未审」
            If Err.Number <> 0 Then Err.Clear
        Else
            Err.Clear
        End If
    End If
    If Not HasCol("doc", "type") Then
        conn.Execute "ALTER TABLE doc ADD COLUMN type bigint NULL"
        If Err.Number = 0 Then
            createdList = createdList & "type|"
            conn.Execute "UPDATE doc SET type = 0 WHERE type IS NULL"       ' 规范化为「电视」
            If Err.Number <> 0 Then Err.Clear
        Else
            Err.Clear
        End If
    End If
    If Not HasCol("doc", "modder") Then
        conn.Execute "ALTER TABLE doc ADD COLUMN modder int NULL"
        If Err.Number = 0 Then
            createdList = createdList & "modder|"
        Else
            Err.Clear
        End If
    End If
    If Not HasCol("doc", "modtime") Then
        conn.Execute "ALTER TABLE doc ADD COLUMN modtime datetime NULL"
        If Err.Number = 0 Then
            createdList = createdList & "modtime|"
        Else
            Err.Clear
        End If
    End If

    ' —— 二、数据转换（doc_reporters 就绪时执行；顺序：清悬空 → 补绑定 → 自愈） ——
    If HasTbl("doc_reporters") Then
        ' 1. 悬空绑定清理（执行前后计数取差值报告；子查询均为他表，删除合法）
        ProbeData
        Dim orphanBefore
        orphanBefore = dBindOrphan
        conn.Execute "DELETE FROM doc_reporters" & _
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
        conn.Execute "INSERT INTO doc_reporters (doc_id, user_id)" & _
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
        conn.Execute "UPDATE doc d" & _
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
    End If

    If Err.Number <> 0 Then
        convErr = convErr & IIf(convErr <> "", "；", "") & Err.Description
        Err.Clear
    End If
    On Error GoTo 0
End If

' 体检（转换后重探测则反映最新状态）
ProbeStruct
ProbeData

' 转换后残留问题提示
If convDone Then
    If dRepBad > 0 Then
        stillWarn = "仍有 " & dRepBad & " 篇稿件主记者缺失/悬空：" & _
                    dRepHeal & " 篇存在绑定（可再次执行转换回填），" & _
                    (dRepBad - dRepHeal) & " 篇无任何绑定（旧用户已删除且未留绑定），" & _
                    "需在稿件编辑页人工指定合作记者，或作废重传。"
    End If
    If structErr <> "" Then
        stillWarn = stillWarn & "结构探测异常：" & Server.HTMLEncode(structErr)
    End If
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
    <h1 class="title is-4">管理中心 · 迁移数据体检</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">

    <p class="help mb-3">
      适用于再次从旧系统迁移/补齐数据之后：自动识别迁移库带回的旧结构与旧的单人记者数据形态，
      智能增补新功能所需字段、把单记者数据转换为绑定表记录。全部转换幂等（可重复执行），
      原子语句防重，不触碰既有有效数据。
    </p>

    <%If convDone And convErr = "" Then%>
    <div class="notification is-success is-light py-2">
      <p class="mb-1"><strong>转换已执行</strong>（可重复执行，重复运行为 0 变更）：</p>
      <ul class="mb-0" style="list-style:disc;padding-left:1.25rem;">
        <li>结构增补：<%If createdList = "" Then%>无缺失，全部就绪<%Else%>新建 <%=Server.HTMLEncode(Replace(createdList, "|", "、"))%><%End If%></li>
        <li>悬空绑定清理：<%Response.Write ConvTxt(convOrphan, "行")%></li>
        <li>主记者绑定补全：<%Response.Write ConvTxt(convBind, "行")%></li>
        <li>主记者自愈回填：<%Response.Write ConvTxt(convHeal, "篇")%></li>
      </ul>
    </div>
    <%End If%>
    <%If convErr <> "" Then%>
    <div class="notification is-danger is-light py-2">转换过程中出现错误（已完成的步骤不受影响）：<%=Server.HTMLEncode(convErr)%></div>
    <%End If%>
    <%If stillWarn <> "" Then%>
    <div class="notification is-warning is-light py-2"><%=stillWarn%></div>
    <%End If%>

    <!-- ===== 一、结构体检与增补 ===== -->
    <div class="box">
      <h2 class="title is-5">一、结构体检与增补</h2>
      <p class="help mb-2">「执行转换」时缺失项自动补建（ALTER/CREATE，缺失才建）；就绪项不触碰。DocPlain 与 doc_reporters 由公共自适应层（docplain.asp）按需补建，旧版 doc.score 计分列如被带回将自动迁移至绑定表后移除。</p>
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
            <td>审稿流程与稿件类型（全平台/新媒）字段；补列后空值规范化为未审/电视<%If Not stStatusGrpOk Then%><br><span class="has-text-danger is-size-7">缺失列：<%=Server.HTMLEncode(Trim(stStatusGrpMiss))%></span><%End If%></td>
            <td><%If stStatusGrpOk Then%><span class="tag is-success is-light">已就绪</span><%Else%><span class="tag is-warning">缺失·将增补</span><%End If%></td>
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
    <div class="box">
      <h2 class="title is-5">二、数据体检与转换</h2>
      <p class="help mb-2">单人记者旧数据 → 新绑定表口径：主记者补绑定、悬空主记者按绑定回填、悬空绑定清理。转换仅在点击「执行转换」后进行。</p>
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
      <p class="help mb-0 has-text-warning-dark">doc_reporters 表缺失：执行转换时将自动建表并迁移旧数据（含旧 doc.score 计分）。</p>
      <%End If%>

      <form method="post" action="admin_migrate.asp?act=convert" class="mt-3" onsubmit="return confirm('确认执行结构增补与数据转换？\n操作幂等，可重复执行；不会修改既有有效数据。');">
        <button class="button is-primary is-link" type="submit">
          <span class="icon is-small"><i data-lucide="arrow-right-left"></i></span>
          <span>执行转换（结构增补 + 单记者数据转绑定 + 自愈）</span>
        </button>
        <p class="help mb-0 mt-1">执行后本会话立即生效；其他在线用户需重新登录后刷新结构缓存。</p>
      </form>
    </div>

    <div class="buttons mt-4">
      <a class="button is-light" href="admin.asp">返回管理中心</a>
      <a class="button is-light" href="fix_doctype.asp">旧稿专栏标签化</a>
    </div>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
