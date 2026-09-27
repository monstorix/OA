<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<%
' 删除稿件（编辑/管理员：gjgl.asp 列表中的删除入口对编辑和管理员显示）
'
' 就地删除（AJAX）：列表页的删除链接由 js/listlive.js 在**确认弹窗之后**改走本分支——
' 原来点删除会整页离开列表 → 「删除成功」页 → 2 秒 meta refresh 回跳 → 列表整页重载，
' 一次删除造成 3~4 秒中断并丢失勾选/滚动。改走 JSON 后由前端就地刷新结果区。
' 要求 ajax=1 **且** 请求头 X-Live-Del: 1（地址栏手改 ajax=1 仍走正常 HTML 流程）；
' 任何失败都回 JSON ok:false，前端据此回退到原链接（即下面这套正常页面流程）——
' 故本分支不改变既有语义，只是多一条出口。
Dim isAjaxDel
isAjaxDel = (Trim(Request.QueryString("ajax") & "") = "1" _
    And Trim(Request.ServerVariables("HTTP_X_LIVE_DEL") & "") = "1")

Sub LiveDelJson(ByVal okFlag, ByVal msg)
    Response.ContentType = "application/json"
    If okFlag Then
        Response.Write "{""ok"":true}"
    Else
        Response.Write "{""ok"":false,""msg"":""" & Replace(msg & "", """", "'") & """}"
    End If
End Sub

If Session("jb") <> "admin" And Session("jb") <> "bj" Then
    If isAjaxDel Then
        LiveDelJson False, "无权限删除稿件"
        Response.End
    End If
    ' 越权删除：回稿件库并经 denied 标记触发自动消隐弹框提示
    Response.Redirect "gjgl.asp?denied=del"
    Response.End
End If

Dim id, strSql, txDel

' ID 格式守卫：含字母等非法格式（如 1913k）或超长返回 -1，按「记录不存在」
' 跳转 notfound 页——不再静默归零跳过删除（防误判操作成功）。空参数仍为 0
' （无操作，保持原行为）。【09-24 约束解除】VBScript.RegExp 为引擎原生
' （Go RE2），锚定模式 ^[0-9]{1,9}$ 与原纯字符扫描逐边界等价（探针 12 例）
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

id = DocIdLng(Request.QueryString("id"))
If id = -1 Then
    conn.Close
    Set conn = Nothing
    If isAjaxDel Then
        LiveDelJson False, "稿件记录号格式不正确"
        Response.End
    End If
    Response.Redirect "notfound.asp?t=doc"
    Response.End
End If

' 删除后的返回目标（back 参数）：承接 search.asp「从检索结果里删除 → 回到同一套
' 条件与页码的结果页」，缺省仍回稿件库；原先一律回稿件库，删除会把用户弹走。
' 防开放重定向：白名单只放行站内两个列表页 + 其查询串（锚定页面名，禁止 //、
' 协议前缀与外站），长度上限 300；非法值静默丢弃并回退默认
Dim backUrl, backRaw, bRe
backUrl = "gjgl.asp"
backRaw = Trim(Request.QueryString("back") & "")
If backRaw <> "" And Len(backRaw) <= 300 Then
    Set bRe = Server.CreateObject("VBScript.RegExp")
    bRe.Pattern = "^(search|gjgl)\.asp(\?[A-Za-z0-9%&=_\.\+-]*)?$"
    If bRe.Test(backRaw) Then backUrl = backRaw
    Set bRe = Nothing
End If

If id <> 0 Then
    ' 【G3DB 迁移】五表删除入同一事务——doc 主行与四张子表（tags/reporters/
    ' revisions/locks）原子清除，中途失败整体回滚，杜绝「主行删了子表留下」
    ' 的半截状态；G3DB 不可用时回退 ADODB 逐条删除（原行为）
    If g3Ready Then
        Set txDel = g3.Begin()
        If Not IsEmpty(txDel) Then
            txDel.Exec "DELETE FROM doc WHERE id=?", id
            txDel.Exec "DELETE FROM doc_tags WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_reporters WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_revisions WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_edit_locks WHERE doc_id=?", id
            If Err.Number <> 0 Then
                Err.Clear
                txDel.Rollback
            Else
                txDel.Commit
            End If
            Set txDel = Nothing
        End If
        If Err.Number <> 0 Then Err.Clear
    Else
        strSql = "DELETE FROM doc WHERE id=" & id
        conn.Execute strSql
        ' 同步清理子表遗留（子表数据与新稿严格隔离——doc.id 删除后断层会被
        ' NextFreeId 自愈复用，遗留行会被继承 ID 的新稿看到）：
        '   doc_tags / doc_reporters 对 doc 外键为 ON DELETE CASCADE，显式清理双保险；
        '   doc_revisions / doc_edit_locks 无外键约束，必须显式删——否则新稿会看到
        '   旧稿的修改记录、或心跳窗口内误显示「正在编辑」横幅。
        '   （docjl 旧文档日志表已从数据库移除，不再清理）
        conn.Execute "DELETE FROM doc_tags WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_reporters WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_revisions WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & id
    End If
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing

' 就地删除出口：资源已在上面释放完毕，此处只回结果（前端据此就地刷新列表）
If isAjaxDel Then
    If id = 0 Then
        LiveDelJson False, "未指定要删除的稿件"
    Else
        LiveDelJson True, ""
    End If
    Response.End
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "删除稿件" %>
<meta http-equiv="refresh" content="2; url=<%=Server.HTMLEncode(backUrl)%>">
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-success">
      <div class="message-header">删除成功</div>
      <div class="message-body">稿件已删除，2 秒后自动返回；也可点下方按钮立即返回。</div>
    </div>
    <div class="buttons is-centered mt-3 mb-0">
      <a class="button is-link" href="<%=Server.HTMLEncode(backUrl)%>">
        <span class="icon is-small"><i data-lucide="arrow-left"></i></span><span>立即返回</span>
      </a>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
