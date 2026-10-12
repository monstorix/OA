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
Set idDic = Crt("Scripting.Dictionary")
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

' RdSvg —— 工具栏内联 SVG 图标（Lucide 0.462 路径节选；自包含文档不加载
' 图标字体，print/xls 双出口亦不受影响——仅在线工具栏字符串内使用）
Function RdSvg(ByVal name)
    Dim p
    p = ""
    Select Case LCase(name)
        Case "pen"
            p = "<path d=""M12 20h9""/><path d=""M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z""/>"
        Case "save"
            p = "<path d=""M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z""/><path d=""M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7""/><path d=""M7 3v4a1 1 0 0 0 1 1h7""/>"
        Case "print"
            p = "<path d=""M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2""/><path d=""M6 9V3a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v6""/><rect x=""6"" y=""14"" width=""12"" height=""8"" rx=""1""/>"
    End Select
    RdSvg = "<svg xmlns=""http://www.w3.org/2000/svg"" viewBox=""0 0 24 24"" fill=""none"" stroke=""currentColor"" stroke-width=""2"" stroke-linecap=""round"" stroke-linejoin=""round"" aria-hidden=""true"">" & p & "</svg>"
End Function

' 在线打印视图：工具栏 + 同一份文档（工具栏在打印时由 @media print 隐藏）
' 【快速编辑】编辑/保存按钮与脚本仅在线视图存在（dl=1 自包含离线文档不带）；
' 可编辑单元格由 RnXlsCells 输出 data-doc/data-k（title 另带 data-raw=原稿标题）
' 【视觉分层（10-12 用户反馈）】工具栏按功能分色避免连片蓝：编辑（模式开关，
' 激活=蓝实底）/ 保存修改（唯一绿色实底，仅在编辑态出现，夹在两个蓝钮之间）/
' 打印（常驻主操作蓝实底）；三钮均带内联 SVG 图标（自包含文档无图标字体）
toolbar = "<div class=""rdx-toolbar"">"
toolbar = toolbar & "<button type=""button"" class=""rt-btn"" id=""rdxEditBtn"">" & RdSvg("pen") & "<span>编辑信息</span></button>"
toolbar = toolbar & "<button type=""button"" class=""rt-btn rt-save"" id=""rdxSaveBtn"" style=""display:none;"">" & RdSvg("save") & "<span id=""rdxSaveLbl"">保存修改</span></button>"
toolbar = toolbar & "<button type=""button"" class=""rt-btn rt-primary"" onclick=""window.print();"">" & RdSvg("print") & "<span>打印 / 另存为 PDF</span></button>"
toolbar = toolbar & "<a class=""rt-btn"" href=""docform_print.asp?ids=" & Server.URLEncode(ids) & "&amp;tpl=" & tplReq & "&amp;dl=1"" download=""" & outName & ".html"">下载 HTML</a>"
toolbar = toolbar & "<a class=""rt-btn"" href=""docform_print.asp?ids=" & Server.URLEncode(ids) & "&amp;tpl=" & tplReq & "&amp;dl=xls"" download=""" & outName & ".xls"">下载 xls</a>"
toolbar = toolbar & "<a class=""rt-btn"" href=""gjgl.asp"">返回稿件库</a>"
toolbar = toolbar & "<span class=""rt-meta"">共 " & fCnt & " 篇 · 每页两篇（A5 对切）· 虚线为切割参考线</span>"
' 编辑态样式（自包含文档约定：样式随工具栏内联，打印态由 RnRenderDocFormHtml 的
' @media print 隐藏工具栏，编辑痕迹亦须还原——此处补两条打印还原规则）
toolbar = toolbar & "<style>"
toolbar = toolbar & ".rdx-toolbar .rt-btn{display:inline-flex;align-items:center;gap:.35rem;}"
toolbar = toolbar & ".rdx-toolbar .rt-btn svg{width:14px;height:14px;flex:none;}"
toolbar = toolbar & ".rdx-toolbar .rt-btn.rt-on{background:#1d5caf;border-color:#1d5caf;color:#fff;}"
toolbar = toolbar & ".rdx-toolbar .rt-btn.rt-save{background:#1f7a3d;border-color:#1f7a3d;color:#fff;}"
toolbar = toolbar & ".rdx-toolbar .rt-btn.rt-save[disabled]{opacity:.6;cursor:default;}"
toolbar = toolbar & "body.rdx-edmode td.rdx-val[data-doc]{box-shadow:inset 0 0 0 1px rgba(29,92,175,.35);}"
toolbar = toolbar & ".rdx-ed-inp,.rdx-ed-sel{width:100%;border:none;outline:none;background:transparent;font:inherit;color:inherit;padding:0;margin:0;box-sizing:border-box;}"
toolbar = toolbar & ".rdx-ed-sel{appearance:none;-webkit-appearance:none;}"
toolbar = toolbar & ".rdx-edtoast{position:fixed;top:10px;left:50%;transform:translateX(-50%);z-index:99;background:#1f7a3d;color:#fff;padding:.5rem 1rem;border-radius:4px;font-size:.875rem;box-shadow:0 2px 8px rgba(0,0,0,.2);font-family:inherit;}"
toolbar = toolbar & ".rdx-edtoast.edx-bad{background:#b3261e;}"
toolbar = toolbar & "@media print{body.rdx-edmode td.rdx-val[data-doc]{box-shadow:none;} .rdx-ed-inp,.rdx-ed-sel{border:none;background:transparent;}}"
toolbar = toolbar & "</style>"
' 快速编辑数据岛：记者候选（oauser 全量 ≤200，主记者改派下拉）与标签分类
' （kind：2 类型=单选 / 3 专栏=多选；分类列未就绪时 tags 岛为空 → JS 禁用标签编辑）
Dim uRs, uJson, tRs, tJsonT, tJsonC
uJson = ""
tJsonT = ""
tJsonC = ""
Set uRs = RnQ("SELECT id, username FROM oauser ORDER BY username LIMIT 200")
Do While Not uRs.EOF
    If uJson <> "" Then uJson = uJson & ","
    uJson = uJson & "{""id"":" & CLng(uRs("id") & "") & ",""name"":""" & Replace(Replace(uRs("username") & "", "\", "\\"), """", "\""") & """}"
    uRs.MoveNext
Loop
uRs.Close
Set uRs = Nothing
If RnTagKindReady() Then
    Set tRs = RnQ("SELECT id, name FROM tags WHERE kind=2 ORDER BY name LIMIT 100")
    Do While Not tRs.EOF
        If tJsonT <> "" Then tJsonT = tJsonT & ","
        tJsonT = tJsonT & "{""id"":" & CLng(tRs("id") & "") & ",""name"":""" & Replace(Replace(tRs("name") & "", "\", "\\"), """", "\""") & """}"
        tRs.MoveNext
    Loop
    tRs.Close
    Set tRs = Nothing
    Set tRs = RnQ("SELECT id, name FROM tags WHERE kind=3 ORDER BY name LIMIT 200")
    Do While Not tRs.EOF
        If tJsonC <> "" Then tJsonC = tJsonC & ","
        tJsonC = tJsonC & "{""id"":" & CLng(tRs("id") & "") & ",""name"":""" & Replace(Replace(tRs("name") & "", "\", "\\"), """", "\""") & """}"
        tRs.MoveNext
    Loop
    tRs.Close
    Set tRs = Nothing
End If
toolbar = toolbar & "<script type=""application/json"" id=""rdxUsers"">[" & uJson & "]</script>"
toolbar = toolbar & "<script type=""application/json"" id=""rdxTags"">{""type"":[" & tJsonT & "],""col"":[" & tJsonC & "]}</script>"
toolbar = toolbar & "<script src=""js/docform_edit.js?v=20261023""></script>"
toolbar = toolbar & "</div>"
htmlDoc = RnRenderDocFormHtml(forms, fCnt, paperV, outName, siteName, toolbar)

RnRelease
Response.ContentType = "text/html"
Response.Charset = "utf-8"
Response.Write htmlDoc
%>
