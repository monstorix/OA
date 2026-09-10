<%
' docplain.asp — DocPlain 生成列自适应（公共包含；依赖全局 conn 与 Session）
'
' 背景：搜索与旧稿标签化的正文匹配依赖 doc.DocPlain 生成列（STORED，剥离 HTML
' 标签与全部空白的纯文本，较逐行运行时正则约 28 倍提速）。手动更换数据库时
' 新库可能没有该列，无条件引用会触发「Unknown column」错误。
'
' 自适应机制：
'   1. 首次使用时查 INFORMATION_SCHEMA.COLUMNS 精确判定列是否存在
'      （表名/列名为代码常量，无注入面），结果缓存于 Session（每会话仅检测一次，
'      换库后重新登录即刷新）；
'   2. 列缺失时尝试一次性自动补列（ALTER TABLE ADD ... STORED 生成列，
'      需要 MariaDB 10.2+/MySQL 5.7+ 与 ALTER 权限；生成列值由表达式派生，
'      补列即自动重建全部行，无数据风险）；
'   3. 补列失败（权限不足/版本过低）时静默回退到运行时正则表达式——
'      功能完全正确，仅失去查询加速。
Dim DocPlainReady

' 检测（必要时自动补列）：返回 True=DocPlain 可用；False=不可用（调用方回退）
Function DocPlainCheck()
    Dim rs, cnt
    DocPlainCheck = False
    On Error Resume Next
    Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS" & _
                          " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'doc' AND COLUMN_NAME = 'DocPlain'")
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    cnt = CLng(rs("cnt") & "")
    rs.Close
    Set rs = Nothing
    If cnt = 0 Then
        conn.Execute "ALTER TABLE doc ADD COLUMN DocPlain mediumtext" & _
                     " GENERATED ALWAYS AS (regexp_replace(regexp_replace(coalesce(DocContent,''),'<[^>]+>',' '),'[[:space:]　]+','')) STORED"
        If Err.Number <> 0 Then
            Err.Clear
            On Error GoTo 0
            Exit Function
        End If
    End If
    On Error GoTo 0
    DocPlainCheck = True
End Function

' 正文匹配表达式：有生成列用列名（快）；无列回退为与生成列定义完全一致的
' 运行时正则（慢但结果相同，保证功能与口径不因环境差异而变）。
' 命名为 ContentPlainExprOf 以避免与宿主页自身的同名包装函数冲突
Function ContentPlainExprOf()
    If IsEmpty(Session("DocPlainReady")) Then
        Session("DocPlainReady") = DocPlainCheck()
    End If
    If Session("DocPlainReady") Then
        ContentPlainExprOf = "DocPlain"
    Else
        ContentPlainExprOf = "REGEXP_REPLACE(REGEXP_REPLACE(COALESCE(DocContent,''),'<[^>]+>',' '),'[[:space:]　]+','')"
    End If
End Function
%>
