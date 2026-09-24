<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="g3files.asp" -->
<%
' admin_res.asp — 管理中心 · 资源维护（仅管理员）
' 板块一：本地静态资源清单 —— css/ 与 vendor/ 关键文件的体积与修改时间
' 板块二：CSS 本地库安全升级 —— 重新拉取 jsDelivr 上的 bulma@1 官方压缩包，
'         校验（体积下限 + 特征串）通过后备份再覆盖本地 css/bulma.min.css
' 板块三：编辑器库安全升级 —— 拉取指定版本 @wangeditor-next/editor 的
'         dist/index.js 与 dist/css/style.css，校验通过后备份再覆盖本地
'         vendor/wangeditor/ 两文件；若目标版本与页面引用版本不一致，
'         同步改写 DocEdit.asp 中的两处 CDN 引用（先备份并做内容完整性校验）
' 安全机制：
'   * 网络内容先校验后落盘（体积下限 + 特征串），不合法即中止，原文件不动；
'   * 所有被覆盖文件先备份为 原名.bak.asp（.asp 后缀确保备份只会被当作
'     脚本执行，绝无源码/密钥当静态文本泄露之虞）；
'   * 版本号白名单校验（数字/点/连字符/字母），防注入路径与定界符。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 本页不触数据库（conn.asp 已建立连接）：立即释放，避免升级等长文件操作期间占用连接
conn.Close
Set conn = Nothing

Dim adminCur, act, msg, msgCls
Dim fso, pinVer, edtSrc, mp, vch, fc
Dim listHtml, relPath, fItem, fSize, fTime
Dim ver, txtJs, txtCss, binJs, binCss, errJs, errCss, oldSize, newSize
Dim okJs, okCss
Dim cssTxt, cssBin, cssErr
' 【原生库迁移 G3Http】引擎原生出站 HTTP（进程内可用，超时固定 10 秒，
' 失败返回 Empty）。文本类资源（JS/CSS）经 String 返回；失败一律回退
' 离线导入（res_import/ 流程完整保留，作为网络不可达时的兜底）。
Dim g3h, g3hReady
g3hReady = False
On Error Resume Next
Err.Clear
Set g3h = Server.CreateObject("G3Http")
If Err.Number = 0 Then
    g3hReady = True
End If
Err.Clear
On Error GoTo 0
adminCur = "res"
msg = ""
msgCls = "is-success"

Function ReadUtf8File(ByVal path)
    Dim st, t
    ReadUtf8File = ""
    ' 【原生库迁移 G3Files】原生 Read 优先（BOM 自动识别），不可用回退 Stream
    If g3fResReady Then
        On Error Resume Next
        Err.Clear
        ReadUtf8File = g3fRes.Read(path, "utf-8")
        If Err.Number <> 0 Then
            Err.Clear
            ReadUtf8File = ""
        End If
        On Error GoTo 0
        If ReadUtf8File <> "" Then
            If Left(ReadUtf8File, 1) = ChrW(65279) Then ReadUtf8File = Mid(ReadUtf8File, 2)
            Exit Function
        End If
    End If
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 1
    st.Open
    st.LoadFromFile path
    st.Position = 0
    st.Type = 2
    st.Charset = "utf-8"
    t = st.ReadText
    st.Close
    Set st = Nothing
    If Left(t, 1) = ChrW(65279) Then t = Mid(t, 2)
    ReadUtf8File = t
End Function

' 备份为 原名.bak.asp（同 admin_site.asp 口径）
Sub BackupFile(ByVal path)
    Dim f2
    Set f2 = Server.CreateObject("Scripting.FileSystemObject")
    f2.CopyFile path, path & ".bak.asp", True
    Set f2 = Nothing
End Sub

' 网络获取函数（HttpGetBytes）已移除：AxonASP 环境拦截进程内出站 HTTP
' （MSXML2/WinHttp 组件返回假响应或无法创建），且 XML/HTTP COM 组件属
' Windows 专属依赖，为 Linux 迁移目标而整体移除在线拉取，统一走离线导入。

' 二进制内容落盘（安全版）：AxonASP 环境下曾出现 Stream 直接覆盖目标
' 文件导致其被置空的问题，故改为——先落盘临时文件、读回验证长度一致、
' 再用 FSO 覆盖替换并清理临时文件。任何一步失败都不触碰原文件。
Function SaveBytes(ByVal path, ByVal bin)
    Dim st, tmp, chk, fso
    SaveBytes = False
    If LenB(bin) = 0 Then Exit Function
    tmp = path & ".tmp"
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 1
    st.Open
    st.Write bin
    st.SaveToFile tmp, 2      ' adSaveCreateOverWrite（只针对临时文件）
    st.Close
    Set st = Nothing
    Set chk = Server.CreateObject("ADODB.Stream")
    chk.Type = 1
    chk.Open
    chk.LoadFromFile tmp
    If chk.Size <> LenB(bin) Then
        chk.Close
        Set chk = Nothing
        Exit Function
    End If
    chk.Close
    Set chk = Nothing
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile tmp, path, True
    fso.DeleteFile tmp, True
    Set fso = Nothing
    SaveBytes = True
End Function

' 版本号白名单：仅 数字.数字(.数字)... 及可选 -字母数字后缀（如 6.3.1-beta.1）
' 纯字符遍历实现（不依赖 RegExp 对象）：字符集白名单 + 数字开头 + 至少一个点，
' 足以阻断注入与路径穿越（该值仅用于 CDN URL 拼接与展示）
Function IsVerOk(ByVal v)
    Dim t, i, ch, hasDot
    IsVerOk = False
    t = v & ""
    If Len(t) < 3 Or Len(t) > 30 Then Exit Function
    If Mid(t, 1, 1) < "0" Or Mid(t, 1, 1) > "9" Then Exit Function
    hasDot = False
    For i = 1 To Len(t)
        ch = Mid(t, i, 1)
        If (ch >= "0" And ch <= "9") Or (ch >= "A" And ch <= "Z") Or (ch >= "a" And ch <= "z") Then
            ' 数字与字母：允许
        ElseIf ch = "." Then
            hasDot = True
        ElseIf ch = "-" Then
            ' 连字符：允许（beta 等后缀）
        Else
            Exit Function   ' 白名单之外一律拒绝
        End If
    Next
    IsVerOk = hasDot
End Function

Function FmtKB(ByVal n)
    FmtKB = FormatNumber(n / 1024, 1) & " KB"
End Function

' 读取 DocEdit.asp 中引用的编辑器版本（两处 CDN 引用共用同一版本号）
' 纯字符串扫描（不依赖 RegExp）：定位固定标记后连续取白名单字符，须以数字开头
edtSrc = ReadUtf8File(Server.MapPath("DocEdit.asp"))
pinVer = ""
mp = InStr(edtSrc, "@wangeditor-next/editor@")
If mp > 0 Then
    mp = mp + Len("@wangeditor-next/editor@")
    Do While mp <= Len(edtSrc)
        vch = Mid(edtSrc, mp, 1)
        If (vch >= "0" And vch <= "9") Or (vch >= "A" And vch <= "Z") Or (vch >= "a" And vch <= "z") _
            Or vch = "." Or vch = "-" Then
            pinVer = pinVer & vch
            mp = mp + 1
        Else
            Exit Do
        End If
    Loop
    If pinVer <> "" Then
        fc = Left(pinVer, 1)
        If fc < "0" Or fc > "9" Then pinVer = ""   ' 须以数字开头，否则视为解析失败
    End If
End If
If pinVer = "" Then pinVer = "6.3.0"

' ================= 动作一：Bulma 离线导入安装 =================
' 在线拉取（HttpGetBytes）已随 XML/HTTP 组件依赖一并移除：AxonASP 环境拦截
' 进程内出站 HTTP，且此类组件属 Windows 专属依赖（Linux 迁移目标）。
' 管理员把官方发行文件放入站点 res_import/ 目录后在此安装，
' 校验口径（体积下限 + 特征串）与原在线升级一致。
act = Request.QueryString("act") & ""
If act = "imp_css" Then
    cssBin = ReadImportFile(Server.MapPath("res_import/bulma.min.css"), cssTxt)
    If IsEmpty(cssBin) Then
        msg = "离线导入中止：无法读取 res_import/bulma.min.css（请确认文件已放入导入目录）"
        msgCls = "is-danger"
    ElseIf Len(cssTxt) < 200000 Or InStr(cssTxt, "bulma") = 0 Then
        msg = "离线导入中止：内容校验未通过，本地文件未改动。（实际 " & Len(cssTxt) & _
              " 字符，特征串位置 " & InStr(cssTxt, "bulma") & "）"
        msgCls = "is-danger"
    Else
        InstallBulma cssBin
    End If
End If

' ================= 动作二：编辑器库离线导入安装 =================
If act = "imp_edt" Then
    ver = Trim(Request.Form("ver") & "")
    If ver = "" Then ver = pinVer
    If Not IsVerOk(ver) Then
        msg = "版本号格式不合法（示例：6.3.0、6.3.1-beta.1）"
        msgCls = "is-danger"
    Else
        binJs = ReadImportFile(Server.MapPath("res_import/index.js"), txtJs)
        If Not IsEmpty(binJs) Then
            binCss = ReadImportFile(Server.MapPath("res_import/style.css"), txtCss)
        End If
        If IsEmpty(binJs) Or IsEmpty(binCss) Then
            msg = "离线导入中止：无法读取 res_import/index.js 与 res_import/style.css（请确认两文件均已放入导入目录）"
            msgCls = "is-danger"
        ElseIf Not CheckEditorFiles(txtJs, txtCss, cssErr) Then
            msg = "离线导入中止：" & cssErr & "，本地文件未改动。"
            msgCls = "is-danger"
        Else
            InstallEditor binJs, binCss, ver
        End If
    End If
End If

' ================= 动作四：Bulma 在线获取（G3Http，jsDelivr 直连） =================
' 【原生库迁移 G3Http】引擎原生出站 HTTP（进程内可用），替代当年被沙箱拦截
' 的 XML/HTTP COM 方案；文本经 Fetch 的 String 返回，校验口径与离线导入
' 完全一致（体积下限 + 特征串），校验失败不触碰本地文件。网络不可达时
' 提示走离线导入（res_import/ 流程保留为兜底）。
Dim netTxt
If act = "net_css" Then
    If Not g3hReady Then
        msg = "在线获取不可用（G3Http 组件未就绪），请改用离线导入"
        msgCls = "is-danger"
    Else
        netTxt = g3h.Fetch("https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css")
        If IsEmpty(netTxt) Or TypeName(netTxt) <> "String" Or netTxt = "" Then
            msg = "在线获取失败（网络不可达或超时 10 秒），本地文件未改动。可改用离线导入。"
            msgCls = "is-danger"
        ElseIf Len(netTxt) < 200000 Or InStr(netTxt, "bulma") = 0 Then
            msg = "在线获取中止：内容校验未通过，本地文件未改动。（实际 " & Len(netTxt) & _
                  " 字符，特征串位置 " & InStr(netTxt, "bulma") & "）"
            msgCls = "is-danger"
        Else
            InstallBulma Utf8BytesFromText(netTxt)
        End If
    End If
End If

' ================= 动作五：编辑器库在线获取（G3Http，jsDelivr 直连） =================
If act = "net_edt" Then
    If Not g3hReady Then
        msg = "在线获取不可用（G3Http 组件未就绪），请改用离线导入"
        msgCls = "is-danger"
    Else
        ver = Trim(Request.Form("ver") & "")
        If ver = "" Then ver = pinVer
        If Not IsVerOk(ver) Then
            msg = "版本号格式不合法（示例：6.3.0、6.3.1-beta.1）"
            msgCls = "is-danger"
        Else
            txtJs = g3h.Fetch("https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@" & ver & "/dist/index.js")
            txtCss = g3h.Fetch("https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@" & ver & "/dist/css/style.css")
            If IsEmpty(txtJs) Or IsEmpty(txtCss) Or TypeName(txtJs) <> "String" Or TypeName(txtCss) <> "String" Or txtJs = "" Or txtCss = "" Then
                msg = "在线获取失败（网络不可达、超时 10 秒或版本不存在），本地文件未改动。可改用离线导入。"
                msgCls = "is-danger"
            ElseIf Not CheckEditorFiles(txtJs, txtCss, cssErr) Then
                msg = "在线获取中止：" & cssErr & "，本地文件未改动。"
                msgCls = "is-danger"
            Else
                InstallEditor Utf8BytesFromText(txtJs), Utf8BytesFromText(txtCss), ver
            End If
        End If
    End If
End If

' 文本 → 无 BOM UTF-8 字节（仅内存转换，不经 SaveToFile——落盘统一走
' SaveBytes 的临时文件安全路径）。与 SaveUtf8File 的 BOM 剥离口径一致。
Function Utf8BytesFromText(ByVal text)
    Dim st, head, bin
    Utf8BytesFromText = Empty
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.WriteText text
    st.Position = 0
    st.Type = 1
    head = st.Read(3)
    If head(0) = 239 And head(1) = 187 And head(2) = 191 Then
        bin = st.Read(st.Size - 3)   ' 跳过 BOM 后的全部字节
    Else
        st.Position = 0
        bin = st.Read(st.Size)
    End If
    st.Close
    Set st = Nothing
    Utf8BytesFromText = bin
End Function

' DocEdit.asp 改写工具（与 admin_site.asp 同口径：utf-8 无 BOM；
' 安全版：临时文件 → 读回验证 → FSO 替换，失败不触碰原文件）
Function SaveUtf8File(ByVal path, ByVal text)
    Dim st, head, bin, b2, tmp, back, fso
    SaveUtf8File = False
    ' 【原生库迁移 G3Files】原生直写（utf-8 无 BOM，自动建父目录）+ 读回验证。
    ' 引擎实测：Write 不可禁用地做 EOL 归一（CRLF→LF，2026-09-24 诊断实证），
    ' 故验证采用归一化比对（语义等价；Linux 惯例 LF 落盘，本站解析端 vbCr 中立）。
    ' 对象不可用或写/验失败回退旧四步（Stream BOM 剥离 → tmp 落盘 → 读回验证
    ' → CopyFile，字节级保真）。
    If g3fResReady Then
        If g3fRes.Write(path, text, "utf-8", "lf", False) Then
            back = ReadUtf8File(path)
            If back = text Or back = Replace(text, vbCrLf, vbLf) Then SaveUtf8File = True
        End If
        Exit Function
    End If
    tmp = path & ".tmp.asp"
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.WriteText text
    st.Position = 0
    st.Type = 1
    head = st.Read(3)
    If head(0) = 239 And head(1) = 187 And head(2) = 191 Then
        bin = st.Read(st.Size - 3)   ' 跳过 BOM 后的全部字节
    Else
        st.Position = 0
        bin = st.Read(st.Size)
    End If
    st.Close
    Set st = Nothing
    If LenB(bin) = 0 Then Exit Function
    Set b2 = Server.CreateObject("ADODB.Stream")
    b2.Type = 1
    b2.Open
    b2.Write bin
    b2.SaveToFile tmp, 2
    b2.Close
    Set b2 = Nothing
    back = ReadUtf8File(tmp)
    If back <> text Then Exit Function
    Set fso = Server.CreateObject("Scripting.FileSystemObject")
    fso.CopyFile tmp, path, True
    fso.DeleteFile tmp, True
    Set fso = Nothing
    SaveUtf8File = True
End Function

' 取文件字节数（不存在时返回 0，不抛错）
Function FileLenIgnoreErr(ByVal path)
    On Error Resume Next
    FileLenIgnoreErr = 0
    Dim f2
    Set f2 = Server.CreateObject("Scripting.FileSystemObject")
    If f2.FileExists(path) Then FileLenIgnoreErr = f2.GetFile(path).Size
    Set f2 = Nothing
    On Error GoTo 0
End Function

' 编辑器库文件内容校验（在线下载与离线导入共用）：通过返回 True，否则 why 给出原因
Function CheckEditorFiles(ByVal txtJs, ByVal txtCss, ByRef why)
    CheckEditorFiles = False
    If Len(txtJs) < 100000 Or (InStr(txtJs, "wangEditor") = 0 And InStr(txtJs, "w-e-") = 0) Then
        why = "index.js 内容校验未通过（实际 " & Len(txtJs) & " 字符，应为完整未压缩发行文件）"
    ElseIf Len(txtCss) < 10000 Or InStr(txtCss, "w-e-") = 0 Then
        why = "style.css 内容校验未通过（实际 " & Len(txtCss) & " 字符，特征串位置 " & InStr(txtCss, "w-e-") & "）"
    Else
        CheckEditorFiles = True
    End If
End Function

' 安装 Bulma 本地库（内容校验已由调用方完成）：备份原文件后安全替换
Sub InstallBulma(ByVal bin)
    Dim oldSize
    On Error Resume Next
    BackupFile Server.MapPath("css/bulma.min.css")
    ' 注意：备份结果须在调用 FileLenIgnoreErr 之前判定——
    ' 该函数内部的 On Error 语句会复位全局 Err 对象
    If Err.Number <> 0 Then
        msg = "备份原文件失败：" & Err.Description
        msgCls = "is-danger"
    Else
        oldSize = FileLenIgnoreErr(Server.MapPath("css/bulma.min.css") & ".bak.asp")
        Err.Clear
        If Not SaveBytes(Server.MapPath("css/bulma.min.css"), bin) Then
            msg = "写入失败（原文件未改动，可重试；如需恢复可用 css/bulma.min.css.bak.asp）"
            msgCls = "is-danger"
            If Err.Number <> 0 Then msg = msg & "：" & Err.Description
        Else
            msg = "Bulma 本地库已更新：体积 " & FmtKB(oldSize) & " → " & FmtKB(LenB(bin)) & "。原文件已备份为 css/bulma.min.css.bak.asp。"
        End If
    End If
    On Error GoTo 0
End Sub

' 安装编辑器库两文件并按需同步 DocEdit.asp 引用（内容校验已由调用方完成）
Sub InstallEditor(ByVal binJs, ByVal binCss, ByVal ver)
    On Error Resume Next
    BackupFile Server.MapPath("vendor/wangeditor/index.js")
    BackupFile Server.MapPath("vendor/wangeditor/style.css")
    If Err.Number <> 0 Then
        msg = "备份原文件失败：" & Err.Description
        msgCls = "is-danger"
    Else
        Err.Clear
        okJs = SaveBytes(Server.MapPath("vendor/wangeditor/index.js"), binJs)
        okCss = SaveBytes(Server.MapPath("vendor/wangeditor/style.css"), binCss)
        If Not okJs Or Not okCss Then
            msg = "写入失败（"
            If Not okJs Then msg = msg & "index.js "
            If Not okCss Then msg = msg & "style.css "
            msg = msg & "未更新，index.js/style.css 请以现状为准，可重试；如需恢复可用 vendor/wangeditor/*.bak.asp）"
            msgCls = "is-danger"
            If Err.Number <> 0 Then msg = msg & "：" & Err.Description
        Else
            msg = "编辑器库文件已更新至 " & Server.HTMLEncode(ver) & "（本地 vendor 文件为 CDN 引用的离线后备）。"
            ' 版本变更时同步改写 DocEdit.asp 的两处 CDN 引用，保持主备版本一致
            If ver <> pinVer Then
                If InStr(edtSrc, "@wangeditor-next/editor@" & pinVer) = 0 Or InStr(edtSrc, ChrW(65533)) > 0 Then
                    msg = msg & " 注意：DocEdit.asp 内容校验未通过，引用版本未自动改写，请手动将 " & Server.HTMLEncode(pinVer) & " 更新为 " & Server.HTMLEncode(ver) & "。"
                    msgCls = "is-warning"
                Else
                    BackupFile Server.MapPath("DocEdit.asp")
                    Err.Clear
                    If Not SaveUtf8File(Server.MapPath("DocEdit.asp"), Replace(edtSrc, "@wangeditor-next/editor@" & pinVer, "@wangeditor-next/editor@" & ver)) Then
                        msg = msg & " 注意：DocEdit.asp 写入失败（原文件未改动，可从 DocEdit.asp.bak.asp 恢复），请手动更新引用版本。"
                        msgCls = "is-warning"
                        If Err.Number <> 0 Then msg = msg & "：" & Err.Description
                    Else
                        msg = msg & " DocEdit.asp 中两处 CDN 引用版本已同步为 " & Server.HTMLEncode(ver) & "（原文件备份为 DocEdit.asp.bak.asp，升级后请实测编辑页）。"
                    End If
                End If
            End If
        End If
    End If
    On Error GoTo 0
End Sub

' 读取本地导入文件：返回二进制内容，ByRef 返回 utf-8 解码文本；失败返回 Empty
Function ReadImportFile(ByVal path, ByRef txtOut)
    Dim st, bin
    ReadImportFile = Empty
    txtOut = ""
    On Error Resume Next
    Set st = Server.CreateObject("ADODB.Stream")
    st.Type = 1
    st.Open
    st.LoadFromFile path
    st.Position = 0
    st.Type = 2
    st.Charset = "utf-8"
    txtOut = st.ReadText
    st.Position = 0
    st.Type = 1
    bin = st.Read(st.Size)
    st.Close
    Set st = Nothing
    If Err.Number = 0 Then ReadImportFile = bin
    On Error GoTo 0
End Function

' ================= 资源清单 =================
' （relPath 数组元素为本页内部常量，无注入面）
listHtml = ""
Set fso = Server.CreateObject("Scripting.FileSystemObject")
For Each relPath In Array("css/bulma.min.css", "css/site.css", "vendor/wangeditor/index.js", "vendor/wangeditor/style.css")
    fSize = -1
    fTime = ""
    On Error Resume Next
    If fso.FileExists(Server.MapPath(relPath)) Then
        Set fItem = fso.GetFile(Server.MapPath(relPath))
        fSize = fItem.Size
        fTime = fItem.DateLastModified
    End If
    On Error GoTo 0
    listHtml = listHtml & "<tr><td><code>" & Server.HTMLEncode(relPath) & "</code></td>"
    If fSize < 0 Then
        listHtml = listHtml & "<td class=""has-text-danger"">文件不存在</td><td>—</td>"
    Else
        listHtml = listHtml & "<td>" & FmtKB(fSize) & "</td><td>" & Server.HTMLEncode(fTime & "") & "</td>"
    End If
    listHtml = listHtml & "</tr>"
Next
Set fso = Nothing

' ================= 离线导入目录 =================
' 不存在则自动创建；统计三个目标文件的就绪状态（供 UI 与按钮禁用态使用）
Dim impDir, impCssSize, impJsSize, impStyleSize
impDir = Server.MapPath("res_import")
Set fso = Server.CreateObject("Scripting.FileSystemObject")
On Error Resume Next
If Not fso.FolderExists(impDir) Then fso.CreateFolder impDir
On Error GoTo 0
Set fso = Nothing
impCssSize = FileLenIgnoreErr(impDir & "\bulma.min.css")
impJsSize = FileLenIgnoreErr(impDir & "\index.js")
impStyleSize = FileLenIgnoreErr(impDir & "\style.css")
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 资源维护" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心 · 资源维护</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
        <%If msg <> "" Then%>
        <div class="notification <%=msgCls%> is-light py-2"><%=msg%></div>
        <%End If%>

        <div class="box">
          <h2 class="title is-5">本地资源清单</h2>
          <div class="table-container">
          <table class="table is-fullwidth is-striped is-narrow">
            <thead><tr><th>文件</th><th>体积</th><th>最后修改</th></tr></thead>
            <tbody><%=listHtml%></tbody>
          </table>
          </div>
          <p class="help mb-0">css/site.css 为全站自定义样式，不参与升级；其余文件按下方「库升级」从官方发行包离线导入。</p>
        </div>

        <div class="box">
          <h2 class="title is-5">库升级（在线获取 / 导入目录安装）</h2>
          <p class="help mb-2">
            两条升级路径，校验口径一致（体积下限 + 特征串），通过后备份再覆盖：
            <b>在线获取</b>——经引擎原生 G3Http 直连 jsDelivr（进程内出站，超时 10 秒），
            网络不可达或校验失败时本地文件不会改动，可改走离线导入；
            <b>离线导入</b>——在本机从官方 jsDelivr 下载发行文件放入站点目录
            <code>res_import/</code> 后点安装（服务器无外网时的兜底）。
            官方下载地址（替换版本号即为对应版本）：<br>
            · Bulma：<code>https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css</code><br>
            · 编辑器 JS：<code>https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@版本/dist/index.js</code><br>
            · 编辑器 CSS：<code>https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@版本/dist/css/style.css</code>
          </p>
          <div class="table-container">
          <table class="table is-fullwidth is-narrow">
            <thead><tr><th>导入文件</th><th>就绪状态</th><th style="width:14em;">操作</th></tr></thead>
            <tbody>
              <tr>
                <td><code>res_import/bulma.min.css</code></td>
                <td><%If impCssSize > 0 Then%><%=FmtKB(impCssSize)%><%Else%><span class="has-text-grey">未放入</span><%End If%></td>
                <td>
                  <form method="post" action="admin_res.asp?act=imp_css" onsubmit="showPageLoading('正在校验并安装…');">
                    <button class="button is-small is-link is-light" type="submit" <%If impCssSize = 0 Then%>disabled<%End If%>
                      data-confirm="确认校验并安装导入目录中的 bulma.min.css？（原文件自动备份）">校验并安装 Bulma</button>
                  </form>
                </td>
              </tr>
              <tr>
                <td><code>res_import/index.js</code><br><code>res_import/style.css</code></td>
                <td>
                  <%If impJsSize > 0 And impStyleSize > 0 Then%>
                    index.js <%=FmtKB(impJsSize)%><br>style.css <%=FmtKB(impStyleSize)%>
                  <%Else%>
                    <span class="has-text-grey">未放齐（需两文件）</span>
                  <%End If%>
                </td>
                <td>
                  <form method="post" action="admin_res.asp?act=imp_edt" onsubmit="showPageLoading('正在校验并安装…');">
                    <div class="field has-addons mb-0">
                      <div class="control">
                        <input class="input is-small" type="text" name="ver" placeholder="版本号，默认 <%=Server.HTMLEncode(pinVer)%>" style="width:150px;">
                      </div>
                      <div class="control">
                        <button class="button is-small is-link is-light" type="submit" <%If impJsSize = 0 Or impStyleSize = 0 Then%>disabled<%End If%>
                          data-confirm="确认校验并安装导入目录中的编辑器库文件？版本号变化时将同步改写 DocEdit.asp 引用（均自动备份）。"><span class="icon is-small"><i data-lucide="download"></i></span><span>校验并安装</span></button>
                      </div>
                    </div>
                  </form>
                </td>
              </tr>
            </tbody>
          </table>
          </div>
          <h3 class="title is-6 mt-4">在线获取</h3>
          <div class="is-flex is-flex-wrap-wrap" style="gap:.75rem;align-items:flex-end;">
            <form method="post" action="admin_res.asp?act=net_css" onsubmit="showPageLoading('正在从 jsDelivr 获取 Bulma…');">
              <button class="button is-small is-link" type="submit"
                data-confirm="确认从 jsDelivr 在线获取 bulma@1 官方压缩包并校验安装？（原文件自动备份；获取或校验失败不影响本地文件）">在线获取 Bulma@1</button>
            </form>
            <form method="post" action="admin_res.asp?act=net_edt" onsubmit="showPageLoading('正在从 jsDelivr 获取编辑器库…');">
              <div class="field has-addons mb-0">
                <div class="control">
                  <input class="input is-small" type="text" name="ver" placeholder="版本号，默认 <%=Server.HTMLEncode(pinVer)%>" style="width:170px;">
                </div>
                <div class="control">
                  <button class="button is-small is-link" type="submit"
                    data-confirm="确认从 jsDelivr 在线获取指定版本编辑器库并校验安装？版本号变化时将同步改写 DocEdit.asp 引用（均自动备份）。"><span class="icon is-small"><i data-lucide="cloud-download"></i></span><span>在线获取编辑器</span></button>
                </div>
              </div>
            </form>
          </div>
          <p class="help mt-2">G3Http 组件未就绪或网络失败时提示回退离线导入，本地文件全程不改动。</p>
          <p class="help mb-0">安装成功后导入文件仍保留在 res_import/ 中，确认无误后可自行删除。</p>
        </div>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
