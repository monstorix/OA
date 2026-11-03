<%
' g3files.asp — G3Files 原生文件库共享引导。【原生库迁移 G3Files】
' 供资源管理类页面（admin_res/admin_site/install）的读写函数做原生快路径；
' g3fResReady=False 时各函数自动回退自身原有的 ADODB.Stream/FSO 实现。
' 与 g3conn.asp（数据库）、jsonout.asp（JSON 序列化）同一引导模式。
Dim g3fRes, g3fResReady
g3fResReady = False
On Error Resume Next
Err.Clear
Set g3fRes = Server.CreateObject("G3Files")
If Err.Number = 0 Then
    g3fResReady = True
End If
Err.Clear
On Error GoTo 0
%>
