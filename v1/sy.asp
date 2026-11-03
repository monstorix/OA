<%
' sy.asp — gjgl.asp 的辅助包含文件
' 注意：本文件被 gjgl.asp 包含，页面已启用 Option Explicit，
' 声明的变量 rssy/qx/sql/i/rs 供整页使用，宿主页不得重复声明

' 将权限串 "1,2,3" 转为 SQL IN 列表（过滤空段与非数字，
' 避免 Access 遗留数据（如末尾逗号）造成 SQL 语法错误）
Function QxToIn(list)
    Dim parts, j, v, out
    out = ""
    parts = Split(list & "", ",")
    For j = 0 To UBound(parts)
        v = Trim(parts(j))
        If v <> "" And IsNumeric(v) Then
            If out <> "" Then out = out & ","
            out = out & v
        End If
    Next
    If out = "" Then out = "0"
    QxToIn = out
End Function

' 权限模型已简化为 记者-编辑-管理员 三级，
' 原制片人/副总审批提醒逻辑随角色取消，此处仅保留公共变量声明
Dim rssy, qx, sql, i, rs
%>
