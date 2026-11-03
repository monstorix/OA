<% @language="vbscript" %>
<%
' =====================================================================
' migrate_dl.asp — 迁移工具包「配置生成下载」（仅管理员）
'
'   ?cfg=1&root=..&mdb=..&host=..&port=..&db=..&user=..
'
' 只生成 migrate.config.ini（**不含口令**——口令在运行工具包时用环境变量提供）。
' 这是工具包的**唯一配置**：Migrate.ps1 与三个 Access 模块（经 MigrateConfig.bas）
' 都读这一份，因此路径/表名/列名只需在这里生成一次。
' 工具包其余文件由 migrate/ 目录直链下载，不经本页。
' 生成内容为 UTF-8（带 BOM）+ CRLF，保存到工具包目录即可直接用。
'
' 注意：三个 .bas 各有一个常量 CFG_INI 指向本文件（默认 <工具包目录>\migrate.config.ini），
'      工具包的 migrate.cmd check 会核对；若把本文件放到别处，请同步这 3 处常量。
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
t = "; =====================================================================" & vbCrLf & _
    "; migrate.config.ini -- 旧系统迁移工具包【唯一配置】（由站点后台生成）" & vbCrLf & _
    ";   * Migrate.ps1 与三个 Access 模块（经 MigrateConfig.bas）都读这一份" & vbCrLf & _
    ";   * 口令不在此文件：运行时  set MYSQL_PWD=你的口令  （只在本窗口有效）" & vbCrLf & _
    ";   * 三个 .bas 各有一个常量 CFG_INI 指向本文件，migrate.cmd check 会核对" & vbCrLf & _
    "; =====================================================================" & vbCrLf & _
    "" & vbCrLf & _
    "[paths]" & vbCrLf & _
    "SourceMdb     = " & vMdb & vbCrLf & _
    "ExportedFiles = " & vRoot & "\ExportedFiles" & vbCrLf & _
    "WorkDir       = " & vRoot & "\doc_work" & vbCrLf & _
    "OutDir        = " & vRoot & "\out" & vbCrLf & _
    "MetaSql       = " & vRoot & "\out\import_meta.sql" & vbCrLf & _
    "MetaReport    = " & vRoot & "\out\meta_report.txt" & vbCrLf & _
    "ContentSql    = " & vRoot & "\out\import_content.sql" & vbCrLf & _
    "" & vbCrLf & _
    "" & vbCrLf & _
    "[db]" & vbCrLf & _
    "DbHost      = " & vHost & vbCrLf & _
    "DbPort      = " & vPort & vbCrLf & _
    "DbName      = " & vDb & vbCrLf & _
    "DbUser      = " & vUser & vbCrLf & _
    "TargetTable = doc_old" & vbCrLf & _
    "DocTable    = Doc" & vbCrLf & _
    "UserTable   = oauser" & vbCrLf & _
    "DocIdCol    = id" & vbCrLf & _
    "BlobCol     = DocContent" & vbCrLf & _
    "UserIdCol   = ID" & vbCrLf & _
    "UserNameCol = UserName" & vbCrLf & _
    "" & vbCrLf & _
    "" & vbCrLf & _
    "[run]" & vbCrLf & _
    "MysqlExe         = mysql" & vbCrLf & _
    "WordRestartEvery = 500" & vbCrLf & _
    "Partitions       = 1" & vbCrLf & _
    "MetaBatchRows    = 200" & vbCrLf

Response.Buffer = True
Response.ContentType = "application/octet-stream"
Response.AddHeader "Content-Disposition", "attachment; filename=migrate.config.ini"
Response.Write ChrW(&HFEFF)      ' UTF-8 BOM：Windows PowerShell 5.1 靠它正确解码中文
Response.Write t
Response.End
%>
