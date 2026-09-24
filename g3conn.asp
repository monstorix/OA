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
        ' 连接池调参（09-24 性能整定）：本对象为每请求一个实例，早退路径
        ' （会话守卫重定向等）不会执行 g3.Close，其池内连接会滞留至寿命截止
        ' ——原 3600 秒寿命 + MaxOpen 20 使泄漏在生产并发下累积至
        ' max_connections 触顶，全部 DB 请求排队 60 秒触发 Deadline（偶发
        ' 拖停的根因，Threads_connected 实测 40 并发请求后滞留不落）。
        ' 现改为：寿命 60 秒（泄漏 1 分钟内自愈；连接重建成本微秒级，见
        ' 09-23 基准 Open 20×=0.16ms）+ 单请求池上限 4（本站单请求最多
        ' 1-2 条并行查询，savedoc 事务亦单连接）+ 空闲仅保留 1 条。
        g3.SetMaxOpenConns 4
        g3.SetMaxIdleConns 1
        g3.SetConnMaxLifetime 60
    End If
    Err.Clear
End If
On Error GoTo 0
%>
