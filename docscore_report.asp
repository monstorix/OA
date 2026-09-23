<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docscore_report.asp — 月度记者计分报表（仅编辑/管理员）
' 输出 XLS：采用「HTML 表格 + Excel MIME」的免组件跨平台方案——
' 不依赖 Excel COM（Windows 专属，违背 Linux 迁移约束），
' Excel/WPS/LibreOffice 均可直接打开；文件头带 UTF-8 BOM 保证中文不乱码。
' 版式（v2 精简）：标题行含站点名称；每位记者一个分组头，下接该记者的
' 稿件明细行（序号/稿件标题/得分），分组尾小计（篇数·核加分数），末行总计。
' 统计口径：仅计「全平台（电视）」稿件（type=0）；得分按「稿件 × 记者」
' 绑定分别计入（doc_reporters.score）。
' 【引擎规避 2.3.22】本页曾触发两类引擎缺陷：①块 If 内的双分支单行
' If/Then/Else 损坏编译器块栈（compile 期 Expected keyword If/End）；
' ②VM 常量池规模敏感（bytecodeLen≈7.8K/constants≈311 附近运行期
' index out of range，HTTP 层表现 hang 后空响应）。因此：判断一律用
' 块状 If；查询用单行短 SQL；站点名经 docplain 的 SiteYamlValue 共用
' 解析器获取（本页不再内联解析副本）；改版时保持此风格勿增体积。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    Response.Write "仅编辑与管理员可导出报表"
    Response.End
End If

' —— 月份参数（规范化 YYYY-MM；非法回退当月）——
Dim m, dTmp
m = Trim(Request.QueryString("m") & "")
If m = "" Or Not IsDate(m & "-01") Then
    m = Year(Now()) & "-" & Right("0" & Month(Now()), 2)
Else
    dTmp = CDate(m & "-01")
    m = Year(dTmp) & "-" & Right("0" & Month(dTmp), 2)
End If

' doc_reporters 自适应（补建失败则分数恒空，仍可输出篇目报表）
Dim scoreOk, scoreExpr
scoreOk = ScoreReady()
scoreExpr = "NULL"
If scoreOk Then scoreExpr = "dr.score"

' —— 明细（按记者分组排序：一稿多记在每个参与记者名下各计一行）——
Dim rsDet
Set rsDet = conn.Execute("SELECT IFNULL(u.username, '（已删除用户）') AS rname, d.DocTitle, " & scoreExpr & " AS score FROM doc_reporters dr INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0 LEFT JOIN oauser u ON u.id = dr.user_id WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' ORDER BY rname ASC, d.id DESC")

' —— 汇总（每记者篇数与核加分数，供分组头与总计）——
Dim rsSum
Set rsSum = conn.Execute("SELECT IFNULL(u.username, '（已删除用户）') AS rname, COUNT(*) AS cnt, COALESCE(SUM(" & scoreExpr & "),0) AS total FROM doc_reporters dr INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0 LEFT JOIN oauser u ON u.id = dr.user_id WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "' GROUP BY u.username ORDER BY rname ASC")

' 汇总读入数组（先于明细遍历，供分组头取用）
Dim sumNames, sumCnts, sumTotals, sumN
sumN = 0
ReDim sumNames(200)
ReDim sumCnts(200)
ReDim sumTotals(200)
Do While Not rsSum.EOF
    sumNames(sumN) = rsSum("rname") & ""
    sumCnts(sumN) = CLng(rsSum("cnt") & "")
    sumTotals(sumN) = rsSum("total") & ""
    If sumTotals(sumN) = "" Then sumTotals(sumN) = "0"
    sumN = sumN + 1
    rsSum.MoveNext
Loop
rsSum.Close
Set rsSum = Nothing

' 站点名称（报表标题用）：经 docplain 的 SiteYamlValue 通用取值器读取
' site.name（内部走 conn 的 SiteYamlRaw Application 缓存）
Dim rptSiteName
rptSiteName = SiteYamlValue("site.name", "融媒体稿件系统")

Function Esc(ByVal s)
    Esc = Server.HTMLEncode(s & "")
End Function

Response.Clear
Response.ContentType = "application/vnd.ms-excel"
Response.AddHeader "Content-Disposition", "attachment; filename=score_" & m & ".xls"
Response.Charset = "utf-8"
' UTF-8 BOM：Excel 依据 BOM 识别编码，避免中文乱码
Response.BinaryWrite ChrB(239) & ChrB(187) & ChrB(191)
%>
<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">
<head><meta charset="utf-8">
<style>
  table { border-collapse: collapse; width: 100%; }
  th, td { border: 1px solid #8ea9cf; padding: 7px 10px; font-size: 14px; }
  th { background: #DCE6F1; font-weight: bold; text-align: center; }
  .grp { background: #EAEFF7; font-weight: bold; }
  .sub { background: #F5F5F5; font-weight: bold; }
  .total { background: #DCE6F1; font-weight: bold; }
  .title { font-size: 18px; font-weight: bold; margin: 4px 0 2px 0; }
  .month { font-size: 13px; color: #555; margin: 0 0 10px 0; }
</style>
</head>
<body>
<div class="title"><%=Esc(rptSiteName)%> 稿件计分月报</div>
<div class="month">统计月份：<%=Esc(m)%></div>
<table>
  <tr>
    <th style="width:4em;">序号</th>
    <th>稿件标题</th>
    <th style="width:7em;">得分</th>
  </tr>
<%
Dim curName, totDocs, totScore, subDocs, subScore, scVal, i2, grpIdx
curName = ""
totDocs = 0
totScore = 0
grpIdx = 0
Do While Not rsDet.EOF
    If curName <> (rsDet("rname") & "") Then
        ' 换记者：输出上一记者小计行；输出新记者分组头
        If curName <> "" Then
%>
  <tr class="sub">
    <td colspan="2">小计：<%=Esc(curName)%>（<%=subDocs%> 篇）</td>
    <td style="text-align:center;"><%=subScore%> 分</td>
  </tr>
<%
        End If
        curName = rsDet("rname") & ""
        subDocs = 0
        subScore = 0
        grpIdx = 0
        For i2 = 0 To sumN - 1
            If sumNames(i2) = curName Then
                subDocs = sumCnts(i2)
                subScore = sumTotals(i2)
                Exit For
            End If
        Next
%>
  <tr class="grp"><td colspan="3">记者：<%=Esc(curName)%></td></tr>
<%
    End If
    scVal = rsDet("score") & ""
    If scVal = "" Then scVal = "尚未评分"
    grpIdx = grpIdx + 1
%>
  <tr>
    <td style="text-align:center;"><%=grpIdx%></td>
    <td><%=Esc(rsDet("DocTitle") & "")%></td>
    <td style="text-align:center;"><%=Esc(scVal)%></td>
  </tr>
<%
    totDocs = totDocs + 1
    If Not IsNull(rsDet("score")) Then totScore = totScore + CDbl(rsDet("score") & "")
    rsDet.MoveNext
Loop
rsDet.Close
Set rsDet = Nothing
' 连接释放：后续输出仅使用已取回的变量，不再触库
conn.Close
Set conn = Nothing
' 末记者小计
If curName <> "" Then
%>
  <tr class="sub">
    <td colspan="2">小计：<%=Esc(curName)%>（<%=subDocs%> 篇）</td>
    <td style="text-align:center;"><%=subScore%> 分</td>
  </tr>
<%
End If
%>
  <tr class="total">
    <td colspan="2">总计（篇目 × 记者）：<%=totDocs%> 行</td>
    <td style="text-align:center;">核加分数 <%=totScore%></td>
  </tr>
</table>
</body>
</html>
