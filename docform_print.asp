<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' docform_print.asp — 审播单打印视图（浏览器打印 / 另存为 PDF 的枢纽）
' 参数：ids —— 稿件 ID CSV（≤100）；tpl —— 审播单模板（0=首个）；dl —— 下载模式：
'   dl=1  → 下载自包含 HTML（可离线打开打印，版式与浏览器一致）
'   dl=xls→ 下载 Excel 兼容表（备用出口）
' 版式：每页两篇、A5 尺寸对切（横向左右两篇竖切 / 纵向上下两篇横切），虚线为切割参考。
' 【为何用浏览器打印出 PDF】G3PDF 原生库实测无法渲染中文（字体注册表仅核心拉丁字体、
'   不支持 TTF 路径与自定义字体），故 PDF 出口采用浏览器打印引擎（字形/版式均可靠）。
' 权限：编辑（bj）与管理员（admin）。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If
If Not RnReady() Then
    RnRelease
    Response.Redirect "rundown.asp?msg=fail"
    Response.End
End If

Dim ids, parts, j, seg, idDic, idArr, dl, tplReq, tplArr, rsL
Dim siteName, paperV, fCnt, forms(), outName, stamp, nowD, htmlDoc, toolbar
Set idDic = Server.CreateObject("Scripting.Dictionary")
ids = Trim(Request.QueryString("ids") & "")
parts = Split(ids, ",")
For j = 0 To UBound(parts)
    seg = Trim(parts(j))
    If seg <> "" And Len(seg) <= 9 Then
        If IsNumeric(seg) And InStr(seg, ".") = 0 Then
            If Not idDic.Exists(CLng(seg)) Then idDic.Add CLng(seg), True
        End If
    End If
Next
If idDic.Count = 0 Then
    RnRelease
    Response.Redirect "gjgl.asp"
    Response.End
End If
If idDic.Count > 100 Then
    RnRelease
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If
idArr = idDic.Keys

' 模板解析：指定 ID → 首个模板 → 内置默认（与导出端点同口径）
tplReq = RnValLng(Request.QueryString("tpl"))
tplArr = RnFormTplById(tplReq)
If Not IsArray(tplArr) Then
    Set rsL = RnQ("SELECT id FROM docform_tpl ORDER BY id LIMIT 1")
    If Not rsL.EOF Then
        tplArr = RnFormTplById(CLng(rsL("id") & ""))
    End If
    rsL.Close
    Set rsL = Nothing
End If
If Not IsArray(tplArr) Then
    tplArr = Array(0, "审播单（默认）", "{sitename} 审播单", "稿件标题|title" & vbLf & "来源（记者）|reporter;播出时间|gjdata" & vbLf & "初审人|blank" & vbLf & "复审人|blank" & vbLf & "终审人|blank" & vbLf & "播音|blank;备注|blank", "", 0, "{type}{col}")
End If

siteName = SiteYamlValue("site.name", "融媒体稿件系统")
paperV = RnValLng(tplArr(5))
If paperV <> 1 Then paperV = 0

ReDim forms(99)
RnDocformForms idArr, idDic.Count, tplArr, siteName, forms, fCnt
If fCnt = 0 Then
    RnRelease
    Response.Redirect "gjgl.asp"
    Response.End
End If

nowD = Now()
stamp = Year(nowD) & Right("0" & Month(nowD), 2) & Right("0" & Day(nowD), 2) & Right("0" & Hour(nowD), 2) & Right("0" & Minute(nowD), 2)
outName = "审播单_" & stamp & "_" & fCnt & "篇"

dl = LCase(Trim(Request.QueryString("dl") & ""))
If dl = "xls" Then
    ' 备用出口：Excel 兼容表（attachment 响应；调用方链接需带 download 属性）
    htmlDoc = RnRenderDocFormXls(forms, fCnt, paperV, outName, siteName)
    RnRelease
    Response.ContentType = "application/vnd.ms-excel"
    Response.Charset = "utf-8"
    Response.AddHeader "Content-Disposition", "attachment; filename=" & outName & ".xls"
    Response.Write htmlDoc
    Response.End
End If
If dl = "1" Then
    ' 下载自包含 HTML（离线可打开打印；浏览器打印版式与在线一致）
    htmlDoc = RnRenderDocFormHtml(forms, fCnt, paperV, outName, siteName, "")
    RnRelease
    Response.ContentType = "text/html"
    Response.Charset = "utf-8"
    Response.AddHeader "Content-Disposition", "attachment; filename=" & outName & ".html"
    Response.Write htmlDoc
    Response.End
End If

' 在线打印视图：工具栏 + 同一份文档（工具栏在打印时由 @media print 隐藏）
toolbar = "<div class=""rdx-toolbar"" style=""position:sticky;top:0;z-index:9;background:#fff;border-bottom:1px solid #ddd;padding:.6rem 1rem;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;"">"
toolbar = toolbar & "<button type=""button"" onclick=""window.print();"" style=""padding:.35rem .9rem;background:#1d5caf;color:#fff;border:0;border-radius:4px;cursor:pointer;"">打印 / 另存为 PDF</button>"
toolbar = toolbar & "<a href=""docform_print.asp?ids=" & Server.URLEncode(ids) & "&amp;tpl=" & tplReq & "&amp;dl=1"" download=""" & outName & ".html"" style=""padding:.35rem .9rem;background:#f2f2f2;border:1px solid #ddd;border-radius:4px;color:#333;text-decoration:none;"">下载 HTML</a>"
toolbar = toolbar & "<a href=""docform_print.asp?ids=" & Server.URLEncode(ids) & "&amp;tpl=" & tplReq & "&amp;dl=xls"" download=""" & outName & ".xls"" style=""padding:.35rem .9rem;background:#f2f2f2;border:1px solid #ddd;border-radius:4px;color:#333;text-decoration:none;"">下载 xls</a>"
toolbar = toolbar & "<span style=""font-size:.8125rem;color:#666;"">共 " & fCnt & " 篇 · 每页两篇（A5 对切）· 虚线为切割参考线</span>"
toolbar = toolbar & "</div>"
htmlDoc = RnRenderDocFormHtml(forms, fCnt, paperV, outName, siteName, toolbar)

RnRelease
Response.ContentType = "text/html"
Response.Charset = "utf-8"
Response.Write htmlDoc
%>
