<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docpreview.asp — 稿件正文快速预览（集中计分页弹窗 iframe 用，仅编辑/管理员）
' 输出纯正文 HTML（doc.DocContent），iframe 以 sandbox（无 allow-scripts）嵌入，
' 内容中的任何脚本均被浏览器禁用，杜绝富文本携带脚本的风险。
' 供所有已登录角色调用：搜索页记者对非本人稿件「仅可预览」的载体即本页
' （sandbox 禁脚本 + 纯正文输出，不暴露任何元数据与写入口）。
' v2（feature/collab-edit）：顶部附最近编辑痕迹（doc_revisions 最新一条，
' RenderRevDiff 服务端转义渲染），让记者直观看到编辑改了哪一处。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim id, rs, t
id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

t = ""
Dim revName, revTime, revDiff
revName = "" : revTime = "" : revDiff = ""
' 【G3DB 迁移试点 2】查询走 G3DB 参数化（id 已 CLng，参数化属纵深防御）。
' G3DB 原生驱动读 DATETIME 无时区偏移（2026-09-24 探针实证），edit_time 无需
' 再 DATE_FORMAT 字符串化；g3Ready=False 时回退 ADODB 旧行为（含原规避）。
If id <> 0 Then
    If g3Ready Then
        Set rs = g3.Query("SELECT DocContent FROM doc WHERE id = ?", id)
        If Not IsEmpty(rs) Then
            If Not rs.EOF Then t = rs("DocContent") & ""
            rs.Close
            Set rs = Nothing
        End If
        If CollabReady() Then
            Dim dHtmlV
            Set rs = g3.Query("SELECT editor_name, edit_time, diff_html FROM doc_revisions WHERE doc_id = ? ORDER BY id DESC LIMIT 1", id)
            If Not IsEmpty(rs) Then
                If Not rs.EOF Then
                    revName = rs("editor_name") & ""
                    revTime = rs("edit_time") & ""
                    If IsDate(revTime) Then revTime = Year(revTime) & "-" & Right("0" & Month(revTime), 2) & "-" & Right("0" & Day(revTime), 2) & " " & Right("0" & Hour(revTime), 2) & ":" & Right("0" & Minute(revTime), 2)
                    dHtmlV = rs("diff_html") & ""
                    revDiff = RenderRevDiff(dHtmlV)
                End If
                rs.Close
                Set rs = Nothing
            End If
        End If
    Else
        Set rs = conn.Execute("SELECT DocContent FROM doc WHERE id=" & id)
        If Not rs.EOF Then t = rs("DocContent") & ""
        rs.Close
        Set rs = Nothing
        If CollabReady() Then
            Dim dHtmlV2
            ' 【时区适配】edit_time DATE_FORMAT 字符串化（引擎非 UTC 时区下 ADODB 读
            ' DATETIME 按 UTC 解释转本地 +8h；ISO 字符串直达零偏移，下方 IsDate 解析正确）
            Set rs = conn.Execute("SELECT editor_name, DATE_FORMAT(edit_time, '%Y-%m-%d %H:%i:%s') AS edit_time, diff_html FROM doc_revisions" & _
                                  " WHERE doc_id=" & id & " ORDER BY id DESC LIMIT 1")
            If Not rs.EOF Then
                revName = rs("editor_name") & ""
                revTime = rs("edit_time") & ""
                If IsDate(revTime) Then revTime = Year(revTime) & "-" & Right("0" & Month(revTime), 2) & "-" & Right("0" & Day(revTime), 2) & " " & Right("0" & Hour(revTime), 2) & ":" & Right("0" & Minute(revTime), 2)
                dHtmlV2 = rs("diff_html") & ""
                revDiff = RenderRevDiff(dHtmlV2)
            End If
            rs.Close
            Set rs = Nothing
        End If
    End If
End If
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing

Response.ContentType = "text/html"
Response.Charset = "utf-8"
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>稿件预览</title>
<link rel="stylesheet" href="css/docpreview.css">
<link rel="stylesheet" href="css/revdiff.css">
</head>
<body>
<%If revDiff <> "" Then%>
<details class="rev-box">
  <summary>最近修改：<%=Server.HTMLEncode(revName)%> · <%=Server.HTMLEncode(revTime)%></summary>
  <div class="rev-diff"><%=revDiff%></div>
</details>
<%End If%>
<%If t = "" Then%>
<p style="color:#888;">该稿件没有正文内容。</p>
<%Else%>
<%=t%>
<%End If%>
</body>
</html>
