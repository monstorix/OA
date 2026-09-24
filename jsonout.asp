<%
' jsonout.asp — JSON 序列化统一出口。【原生库迁移 G3JSON】
' 用法：构建 Scripting.Dictionary（值可为 String/数值/Boolean/Dictionary/
'       VBScript 数组）→ jOut = JsonOut(dict) → 非空则 Response.Write jOut，
'       空串则回退本页原有的手拼拼接输出（各端点保留原行为，绝不因此 500）。
' Stringify 语义（docs.md）：递归遍历 Dictionary/Array；Go 端转义完整覆盖
'       引号/反斜杠/换行/控制字符/Unicode 行分隔符——手拼方案（Replace 反斜杠
'       引号、vbCr/Lf 换空格）均为有损降级，本模块消除该类缺口。
Dim g3j, g3jReady
g3jReady = False
On Error Resume Next
Err.Clear
Set g3j = Server.CreateObject("G3JSON")
If Err.Number = 0 Then
    g3jReady = True
End If
Err.Clear
On Error GoTo 0

Function JsonOut(ByVal dict)
    JsonOut = ""
    If Not g3jReady Then Exit Function
    On Error Resume Next
    Err.Clear
    JsonOut = g3j.Stringify(dict)
    If Err.Number <> 0 Then
        Err.Clear
        JsonOut = ""
    End If
    On Error GoTo 0
End Function

' 新建空 JSON 数组容器（【09-24 晚探针】NewArray 经 Stringify 输出 []，且可
' ReDim Preserve 后填充——替代 Split 零长度数组序列化为 [""] 的陷阱形态）。
' g3j 不可用时返回 Empty，调用方以 IsArray 判别后自行回退手拼路径
Function JsonNewArr()
    JsonNewArr = Empty
    If Not g3jReady Then Exit Function
    On Error Resume Next
    Err.Clear
    JsonNewArr = g3j.NewArray()
    If Err.Number <> 0 Then
        Err.Clear
        JsonNewArr = Empty
    End If
    On Error GoTo 0
End Function
%>
