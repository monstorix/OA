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
' 不再输出：统计口径介绍、记录号、提交时间、审稿状态。
' 统计口径（固定，不在报表中展开）：仅计「全平台（电视）」稿件（type=0）；
' 得分按「稿件 × 记者」绑定分别计入（doc_reporters.score）。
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
If scoreOk Then scoreExpr = "dr.score" Else scoreExpr = "NULL"

' —— 明细（按记者分组排序：一稿多记在每个参与记者名下各计一行）——
' 仅取报表实际使用的列（标题/得分），记录号与审稿状态不再输出
' 【引擎规避】长链 & _ 续行拼接（8+ 操作数）会触发 AxonASP 编译形态缺陷：
' 链首多个字符串字面量被折叠成单个 JSObject，SQL 头部整体丢失（表现为
' MariaDB 1064 "near 'False2026-09'"）。必须逐段短拼接，勿合并回单链。
Dim rsDet, strSqlDet
strSqlDet = "SELECT IFNULL(u.用户名, '（已删除用户）') AS rname, d.DocTitle, " & scoreExpr & " AS score"
strSqlDet = strSqlDet & " FROM doc_reporters dr"
strSqlDet = strSqlDet & " INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0"
strSqlDet = strSqlDet & " LEFT JOIN oauser u ON u.id = dr.user_id"
strSqlDet = strSqlDet & " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "'"
strSqlDet = strSqlDet & " ORDER BY rname ASC, d.id DESC"
Set rsDet = conn.Execute(strSqlDet)

' —— 汇总（每记者篇数与核加分数，供分组头与总计）——
' 同上：逐段短拼接（引擎长链编译规避）
Dim rsSum, strSqlSum
strSqlSum = "SELECT IFNULL(u.用户名, '（已删除用户）') AS rname, COUNT(*) AS cnt, COALESCE(SUM(" & scoreExpr & "),0) AS total"
strSqlSum = strSqlSum & " FROM doc_reporters dr"
strSqlSum = strSqlSum & " INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0"
strSqlSum = strSqlSum & " LEFT JOIN oauser u ON u.id = dr.user_id"
strSqlSum = strSqlSum & " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "'"
strSqlSum = strSqlSum & " GROUP BY u.用户名 ORDER BY rname ASC"
Set rsSum = conn.Execute(strSqlSum)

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

' 站点名称（报表标题用）：从 conn 的 SiteYamlRaw 缓存内联解析 site.name，
' 解析口径与 conn/siteinfo 一致；不新增 include（AxonASP 页面级缓存怪癖）
Dim rptSiteName, yRows, yRow, yI, yT, yPos, yIndent, yK, yV, ySec
rptSiteName = "融媒体稿件系统"
ySec = ""
yRows = Split(Replace(SiteYamlRaw(), vbCr, ""), vbLf)
For yI = 0 To UBound(yRows)
    yRow = yRows(yI)
    If Left(yRow, 2) = "' " Then
        yRow = Mid(yRow, 3)
    ElseIf yRow = "'" Then
        yRow = ""
    End If
    yRow = RTrim(yRow)
    If Trim(yRow) <> "" And Left(Trim(yRow), 1) <> "#" Then
        yIndent = (Left(yRow, 1) = " ")
        yT = Trim(yRow)
        yPos = InStr(yT, ":")
        If yPos > 0 Then
            yK = Trim(Left(yT, yPos - 1))
            yV = Trim(Mid(yT, yPos + 1))
            If Len(yV) >= 2 And Left(yV, 1) = """" And Right(yV, 1) = """" Then
                yV = Mid(yV, 2, Len(yV) - 2)
            End If
            If yV = "" And Not yIndent Then
                ySec = yK
            ElseIf yIndent And ySec = "site" And yK = "name" Then
                If Trim(yV) <> "" Then rptSiteName = yV
            End If
        End If
    End If
Next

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
  /* 版式 v2：字号提升（正文 14px / 标题 18px），加大内边距，阅读更舒适 */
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
        ' 换记者：输出上一记者小计行（姓名·篇数·核加分数）；输出新记者分组头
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
