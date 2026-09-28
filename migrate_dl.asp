<% @language="vbscript" %>
<%
' =====================================================================
' migrate_dl.asp — 迁移工具包「配置生成下载」（仅管理员）
'
'   ?cfg=1&root=..&mdb=..&host=..&port=..&db=..&user=..
'
' 只生成 migrate.config.psd1（**不含口令**——口令在运行工具包时用环境变量提供）。
' 工具包其余文件由 migrate/ 目录直链下载，不经本页。
' 生成内容为 UTF-8（带 BOM）+ CRLF：保存为 migrate.config.psd1 即可直接用。
'
' 注意：若工作目录不是默认的 D:\Migrate，三个 .bas 里的 CFG_ 常量也要一起改
'      （迁移准备面板与工具包的 migrate.cmd check 都会提示这次核对）。
' =====================================================================
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' —— 取值与校验：禁止换行/引号/尖括号/分号（防止破坏生成文件与配置语法）——
Function ChkVal(ByVal s)
    Dim x
    x = Trim(s & "")
    If InStr(x, vbCr) > 0 Or InStr(x, vbLf) > 0 Or InStr(x, """") > 0 Or InStr(x, "'") > 0 _
       Or InStr(x, "<") > 0 Or InStr(x, ">") > 0 Or InStr(x, ";") > 0 Then
        ChkVal = ""
    Else
        ChkVal = x
    End If
End Function

Dim vRoot, vMdb, vHost, vPort, vDb, vUser
vRoot = ChkVal(Request.QueryString("root") & "")
vMdb = ChkVal(Request.QueryString("mdb") & "")
vHost = ChkVal(Request.QueryString("host") & "")
vPort = ChkVal(Request.QueryString("port") & "")
vDb = ChkVal(Request.QueryString("db") & "")
vUser = ChkVal(Request.QueryString("user") & "")

If vRoot = "" Then vRoot = "D:\Migrate"
If vMdb = "" Then vMdb = vRoot & "\g3.mdb"
If vHost = "" Then vHost = "127.0.0.1"
If vPort = "" Then vPort = "3306"
If vUser = "" Then vUser = "root"

Dim t
t = "# =====================================================================" & vbCrLf & _
    "# migrate.config.psd1 -- 旧系统迁移工具包【唯一配置】" & vbCrLf & _
    "#   * 本文件由站点后台「管理中心 → 迁移数据体检 → 迁移准备」按填写内容生成" & vbCrLf & _
    "#   * 【口令不写在此文件】运行时用环境变量提供：" & vbCrLf & _
    "#         set MYSQL_PWD=你的口令        （只在当前命令行窗口有效，推荐）" & vbCrLf & _
    "#   * 若工作目录不是 D:\Migrate，请同步修改 ExportOLE.bas / ExportDocMeta.bas 里的" & vbCrLf & _
    "#     CFG_ 常量（migrate.cmd check 会逐条核对，不一致会报错）" & vbCrLf & _
    "# =====================================================================" & vbCrLf & _
    "@{" & vbCrLf & _
    "" & vbCrLf & _
    "    # ---------- 路径 ----------" & vbCrLf & _
    "    SourceMdb     = '" & vMdb & "'" & vbCrLf & _
    "    ExportedFiles = '" & vRoot & "\ExportedFiles'" & vbCrLf & _
    "    WorkDir       = '" & vRoot & "\doc_work'" & vbCrLf & _
    "    OutDir        = '" & vRoot & "\out'" & vbCrLf & _
    "    MetaSql       = '" & vRoot & "\out\import_meta.sql'" & vbCrLf & _
    "    MetaReport    = '" & vRoot & "\out\meta_report.txt'" & vbCrLf & _
    "    ContentSql    = '" & vRoot & "\out\import_content.sql'" & vbCrLf & _
    "" & vbCrLf & _
    "    # ---------- 数据库（口令见文件头）----------" & vbCrLf & _
    "    DbHost      = '" & vHost & "'" & vbCrLf & _
    "    DbPort      = " & vPort & vbCrLf & _
    "    DbName      = '" & vDb & "'" & vbCrLf & _
    "    DbUser      = '" & vUser & "'" & vbCrLf & _
    "    TargetTable = 'doc_old'" & vbCrLf & _
    "    DocTable    = 'Doc'" & vbCrLf & _
    "    UserTable   = 'oauser'" & vbCrLf & _
    "    DocIdCol    = 'id'" & vbCrLf & _
    "    BlobCol     = 'DocContent'" & vbCrLf & _
    "    UserIdCol   = 'ID'" & vbCrLf & _
    "    UserNameCol = 'UserName'" & vbCrLf & _
    "" & vbCrLf & _
    "    # ---------- 工具与运行参数 ----------" & vbCrLf & _
    "    MysqlExe         = 'mysql'" & vbCrLf & _
    "    WordRestartEvery = 500" & vbCrLf & _
    "    Partitions       = 1" & vbCrLf & _
    "}" & vbCrLf

Response.Buffer = True
Response.ContentType = "application/octet-stream"
Response.AddHeader "Content-Disposition", "attachment; filename=migrate.config.psd1"
Response.Write ChrW(&HFEFF)      ' UTF-8 BOM：Windows PowerShell 5.1 靠它正确解码中文
Response.Write t
Response.End
%>
