<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<!--#include file="docplain.asp"-->
<!--#include file="rundown_lib.asp"-->
<%
' docform_export.asp — 审播单批量生成（供稿件库批量模式 fetch）
' 入参：ids —— 稿件 ID CSV（纯数字、去重、≤100）；tpl —— 审播单模板 ID（0=首个模板）
' 输出：**单个 xls（Excel 兼容 HTML）**——每页两篇、A5 尺寸对切，打印设置内置：
'   paper=0 横向 A4：每行两篇并列（中间空列作切割位，竖切）
'   paper=1 纵向 A4：上下两篇（中间空行作切割位，横切）
'   页面设置：A4(索引 9)、方向随模板、页边距 0.3~0.4in、适配页宽、隐藏网格线
' 返回：JSON {"ok":true,"count":N,"paper":P,"ext":"xls","name":"审播单_日期_N篇","html":"<xls 文档>"}
' 权限：编辑（bj）与管理员（admin）——审播单是审签用表，记者无权生成。
' 【引擎规避】短语句拼接；无单行双分支 If；DATETIME 走 DATE_FORMAT。
Response.ContentType = "application/json"
Response.Charset = "utf-8"

If Session("jb") = "" Or Not RnReady() Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""登录状态已失效或数据未就绪""}"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""无权限生成审播单""}"
    Response.End
End If

Dim idList, parts, j, seg, idDic, idArr
Set idDic = Server.CreateObject("Scripting.Dictionary")
idList = Trim(Request.QueryString("ids") & "")
parts = Split(idList, ",")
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
    Response.Write "{""ok"":false,""msg"":""未选择稿件""}"
    Response.End
End If
If idDic.Count > 100 Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""一次最多生成 100 份审播单""}"
    Response.End
End If
idArr = idDic.Keys

' 模板解析：指定 ID → 首个模板 → 内置默认（缺失不阻断）
Dim tplReq, tplArr
tplReq = RnValLng(Request.QueryString("tpl"))
tplArr = RnFormTplById(tplReq)
Dim rsL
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

Dim siteName, wantContent, paperV
siteName = SiteYamlValue("site.name", "融媒体稿件系统")
paperV = RnValLng(tplArr(5))
If paperV <> 1 Then paperV = 0

Dim cellCnt
Dim forms()

ReDim forms(99)
' 逐稿取数与行块生成抽至库中（与打印视图共用，避免两处重复实现）
RnDocformForms idArr, idDic.Count, tplArr, siteName, forms, cellCnt

If cellCnt = 0 Then
    RnRelease
    Response.Write "{""ok"":false,""msg"":""没有可生成的稿件（记录号不存在）""}"
    Response.End
End If

Dim stamp, outName, outHtml, outExt, outMode
Dim nowD
nowD = Now()
stamp = Year(nowD) & Right("0" & Month(nowD), 2) & Right("0" & Day(nowD), 2) & Right("0" & Hour(nowD), 2) & Right("0" & Minute(nowD), 2)
outName = "审播单_" & stamp & "_" & cellCnt & "篇"
' mode：html（默认，可打印 HTML——浏览器打印/另存 PDF 版式与中文均可靠）
'       xls（Excel 兼容表，备用出口）
outMode = LCase(Trim(Request.QueryString("mode") & ""))
If outMode <> "xls" Then outMode = "html"
If outMode = "xls" Then
    outHtml = RnRenderDocFormXls(forms, cellCnt, paperV, outName, siteName)
    outExt = "xls"
Else
    outHtml = RnRenderDocFormHtml(forms, cellCnt, paperV, outName, siteName, "")
    outExt = "html"
End If

Response.Write "{""ok"":true,""count"":" & cellCnt
Response.Write ",""paper"":" & paperV
Response.Write ",""ext"":""" & outExt & """"
Response.Write ",""name"":" & RnJsonStr(outName)
Response.Write ",""html"":" & RnJsonStr(outHtml) & "}"

RnRelease
%>
