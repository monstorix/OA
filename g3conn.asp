<%
' g3conn.asp — G3DB 原生库接入层（feature/g3db-migration 分支）
' 须在 conn.asp 之后包含：复用其解析出的 CFG_* 配置（同一份 yaml 单一来源）。
' 与 ADODB conn 并存、按页渐进迁移：页面加一行 include 即获得 g3/g3Ready，
' 未迁移页面完全不受影响；全部迁移完成后可回过来让 conn.asp 按开关跳过
' ADODB 打开（省去每请求一条闲置连接，届时再做）。
' 失败语义：CreateObject/Open 任一步失败 → g3Ready=False，页面走自身回退
' 分支（保持旧行为），绝不因此 500。
' DSN 注意：mysql DSN 中密码含 @ : / 等字符需转义——当前 yaml 凭据为简单
' 字符集；若未来改用复杂口令，此处需补 DSN 转义。
' 资源释放：页面结束时须 g3.Close + Set g3 = Nothing（与 conn 同一约定）。
' 【引擎规避 2.3.22】全文件禁用单行 If...Then...Else 双分支写法。
Dim g3, g3Ready
g3Ready = False
On Error Resume Next
Err.Clear
Set g3 = Server.CreateObject("G3DB")
If Err.Number = 0 Then
    Dim g3Dsn
    g3Dsn = CFG_USER & ":" & CFG_PASS & "@tcp(" & CFG_SERVER & ":" & CFG_PORT & ")/" & CFG_DB
    If g3.Open("mysql", g3Dsn) Then
        g3Ready = True
        ' 连接池上限：略高于引擎 vm_pool_size（10），防止极端并发放大 DB 连接数；
        ' 连接最长寿命 1 小时，避免长期持有后的静默失效
        g3.SetMaxOpenConns 20
        g3.SetMaxIdleConns 10
        g3.SetConnMaxLifetime 3600
    End If
    Err.Clear
End If
On Error GoTo 0
%>
