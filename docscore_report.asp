<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="docplain.asp"-->
<%
' docscore_report.asp — 月度记者计分报表（仅编辑/管理员）
' 输出 XLS：采用「HTML 表格 + Excel MIME」的免组件跨平台方案——
' 不依赖 Excel COM（Windows 专属，违背 Linux 迁移约束），
' Excel/WPS/LibreOffice 均可直接打开；文件头带 UTF-8 BOM 保证中文不乱码。
' 版式（单表整合，去冗余）：每位记者一个分组头（仅记者名），下接该记者的
' 稿件明细行（组内序号/记录号/标题/提交时间/审稿状态/得分），分组尾小计行
' （姓名 · 篇数 · 核加分数——篇数与分数只在此处出现一次），末行总计。
' 统计口径：仅计「全平台（电视）」稿件（type=0）；得分按「稿件 × 记者」绑定
' 分别计入（doc_reporters.score）。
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
Dim rsDet
Set rsDet = conn.Execute("SELECT IFNULL(u.用户名, '（已删除用户）') AS rname, d.id, d.DocTitle, d.Docdata, d.status+0 AS statusNum, " & scoreExpr & " AS score" & _
                         " FROM doc_reporters dr" & _
                         " INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0" & _
                         " LEFT JOIN oauser u ON u.id = dr.user_id" & _
                         " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "'" & _
                         " ORDER BY rname ASC, d.id DESC")

' —— 汇总（每记者篇数与核加分数，供分组头与总计）——
Dim rsSum
Set rsSum = conn.Execute("SELECT IFNULL(u.用户名, '（已删除用户）') AS rname, COUNT(*) AS cnt, COALESCE(SUM(" & scoreExpr & "),0) AS total" & _
                         " FROM doc_reporters dr" & _
                         " INNER JOIN doc d ON d.id = dr.doc_id AND d.type = 0" & _
                         " LEFT JOIN oauser u ON u.id = dr.user_id" & _
                         " WHERE DATE_FORMAT(d.Docdata, '%Y-%m') = '" & m & "'" & _
                         " GROUP BY u.用户名 ORDER BY rname ASC")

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

Function Esc(ByVal s)
    Esc = Server.HTMLEncode(s & "")
End Function
Function StText(ByVal n)
    If n = 1 Then StText = "已通过" ElseIf n = 2 Then StText = "未通过" Else StText = "未审"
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
  table { border-collapse: collapse; }
  th, td { border: 1px solid #999; padding: 4px 8px; font-size: 12px; }
  th { background: #DCE6F1; font-weight: bold; }
  .grp { background: #EAEFF7; font-weight: bold; }
  .sub { background: #F5F5F5; font-weight: bold; }
  .total { background: #DCE6F1; font-weight: bold; }
  h2 { font-size: 14px; margin: 12px 0 4px 0; }
</style>
</head>
<body>
<h2>稿件计分月报表（<%=Esc(m)%>）· 统计口径：全平台（电视）稿件，得分按参与记者分别计入</h2>
<table>
  <tr>
    <th style="width:4em;">序号</th>
    <th style="width:6em;">记录号</th>
    <th>稿件标题</th>
    <th style="width:16em;">提交时间</th>
    <th style="width:8em;">审稿状态</th>
    <th style="width:7em;">得分</th>
  </tr>
<%
Dim curName, totDocs, totScore, subDocs, subScore, scVal, stNum, i2, grpIdx
curName = ""
totDocs = 0
totScore = 0
grpIdx = 0
Do While Not rsDet.EOF
    If curName <> (rsDet("rname") & "") Then
        ' 换记者：输出上一记者小计行（姓名 · 篇数 · 核加分数）；输出新记者分组头
        If curName <> "" Then
%>
  <tr class="sub">
    <td colspan="2">小计：<%=Esc(curName)%>（<%=subDocs%> 篇）</td>
    <td colspan="2"></td>
    <td>核加分数</td>
    <td><%=subScore%></td>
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
  <tr class="grp"><td colspan="6">记者：<%=Esc(curName)%></td></tr>
<%
    End If
    stNum = rsDet("statusNum") & ""
    If stNum = "" Then stNum = 0 Else stNum = CLng(stNum)
    scVal = rsDet("score") & ""
    If scVal = "" Then scVal = "尚未评分"
    grpIdx = grpIdx + 1
%>
  <tr>
    <td><%=grpIdx%></td>
    <td><%=CLng(rsDet("id"))%></td>
    <td><%=Esc(rsDet("DocTitle") & "")%></td>
    <td><%=Esc(rsDet("Docdata") & "")%></td>
    <td><%=StText(stNum)%></td>
    <td><%=Esc(scVal)%></td>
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
    <td colspan="2"></td>
    <td>核加分数</td>
    <td><%=subScore%></td>
  </tr>
<%
End If
%>
  <tr class="total"><td colspan="2">总计（篇目 × 记者）</td><td colspan="2"><%=totDocs%> 行</td><td>核加分数</td><td><%=totScore%></td></tr>
</table>
</body>
</html>
