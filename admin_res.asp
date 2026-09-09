<% @language="vbscript" %>
<!--#include file="conn.asp" -->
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
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim adminCur, act, msg, msgCls
Dim fso, pinVer, edtSrc, re, ms
Dim listHtml, relPath, fItem, fSize, fTime
Dim ver, txtJs, txtCss, binJs, binCss, errJs, errCss, oldSize, newSize
Dim okJs, okCss
adminCur = "res"
msg = ""
msgCls = "is-success"

Function ReadUtf8File(ByVal path)
    Dim st, t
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

' 网络获取：返回二进制内容（ByRef 返回 utf-8 解码文本与错误描述）
Function HttpGetBytes(ByVal url, ByRef errDesc, ByRef txtOut)
    Dim h, st, bin
    errDesc = ""
    txtOut = ""
    HttpGetBytes = Empty
    On Error Resume Next
    Set h = Server.CreateObject("MSXML2.ServerXMLHTTP.6.0")
    If Err.Number <> 0 Then
        errDesc = "无法创建 HTTP 组件：" & Err.Description
    Else
        h.setTimeouts 10000, 10000, 30000, 120000
        h.Open "GET", url, False
        h.Send
        If Err.Number <> 0 Then
            errDesc = "网络请求失败：" & Err.Description
        ElseIf h.Status <> 200 Then
            errDesc = "下载失败：HTTP 状态 " & h.Status & "（版本号或路径可能不存在）"
        Else
            Set st = Server.CreateObject("ADODB.Stream")
            st.Type = 1
            st.Open
            st.Write h.responseBody
            st.Position = 0
            st.Type = 2
            st.Charset = "utf-8"
            txtOut = st.ReadText
            st.Position = 0
            st.Type = 1
            bin = st.Read
            st.Close
            Set st = Nothing
            HttpGetBytes = bin
        End If
        Set h = Nothing
    End If
    On Error GoTo 0
End Function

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
Function IsVerOk(ByVal v)
    Dim r
    IsVerOk = False
    Set r = New RegExp
    r.Pattern = "^[0-9]+(\.[0-9]+){1,3}([-0-9A-Za-z.]{0,30})$"
    IsVerOk = r.Test(v)
    Set r = Nothing
End Function

Function FmtKB(ByVal n)
    FmtKB = FormatNumber(n / 1024, 1) & " KB"
End Function

' 读取 DocEdit.asp 中引用的编辑器版本（两处 CDN 引用共用同一版本号）
edtSrc = ReadUtf8File(Server.MapPath("DocEdit.asp"))
pinVer = ""
Set re = New RegExp
re.Pattern = "@wangeditor-next/editor@([0-9][0-9A-Za-z.\-]*)"
re.Global = False
Set ms = re.Execute(edtSrc)
If ms.Count > 0 Then pinVer = ms(0).SubMatches(0)
Set ms = Nothing
Set re = Nothing
If pinVer = "" Then pinVer = "6.3.0"

' ================= 动作一：CSS 本地库升级 =================
act = Request.QueryString("act") & ""
If act = "upg_css" Then
    Dim cssTxt, cssBin, cssErr
    cssBin = HttpGetBytes("https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css", cssErr, cssTxt)
    If cssErr <> "" Then
        msg = "Bulma 升级中止：" & cssErr
        msgCls = "is-danger"
    ElseIf Len(cssTxt) < 200000 Or InStr(cssTxt, "bulma") = 0 Then
        msg = "Bulma 升级中止：下载内容校验未通过（体积或特征串异常），本地文件未改动。"
        msgCls = "is-danger"
    Else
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
            If Not SaveBytes(Server.MapPath("css/bulma.min.css"), cssBin) Then
                msg = "写入失败（原文件未改动，可重试；如需恢复可用 css/bulma.min.css.bak.asp）"
                msgCls = "is-danger"
                If Err.Number <> 0 Then msg = msg & "：" & Err.Description
            Else
                msg = "Bulma 本地库已升级：体积 " & FmtKB(oldSize) & " → " & FmtKB(LenB(cssBin)) & "。原文件已备份为 css/bulma.min.css.bak.asp。"
            End If
        End If
        On Error GoTo 0
    End If
End If

' ================= 动作二：编辑器库升级 =================
If act = "upg_edt" Then
    ver = Trim(Request.Form("ver") & "")
    If ver = "" Then ver = pinVer
    If Not IsVerOk(ver) Then
        msg = "版本号格式不合法（示例：6.3.0、6.3.1-beta.1）"
        msgCls = "is-danger"
    Else
        binJs = HttpGetBytes("https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@" & ver & "/dist/index.js", errJs, txtJs)
        If errJs = "" Then
            binCss = HttpGetBytes("https://cdn.jsdelivr.net/npm/@wangeditor-next/editor@" & ver & "/dist/css/style.css", errCss, txtCss)
        End If
        If errJs <> "" Or errCss <> "" Then
            msg = "编辑器升级中止：" & errJs & errCss
            msgCls = "is-danger"
        ElseIf Len(txtJs) < 100000 Or (InStr(txtJs, "wangEditor") = 0 And InStr(txtJs, "w-e-") = 0) Then
            msg = "编辑器升级中止：index.js 内容校验未通过，本地文件未改动。"
            msgCls = "is-danger"
        ElseIf Len(txtCss) < 10000 Or InStr(txtCss, "w-e-") = 0 Then
            msg = "编辑器升级中止：style.css 内容校验未通过，本地文件未改动。"
            msgCls = "is-danger"
        Else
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
        End If
    End If
End If

' DocEdit.asp 改写工具（与 admin_site.asp 同口径：utf-8 无 BOM；
' 安全版：临时文件 → 读回验证 → FSO 替换，失败不触碰原文件）
Function SaveUtf8File(ByVal path, ByVal text)
    Dim st, head, bin, b2, tmp, back, fso
    SaveUtf8File = False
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
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>管理中心 - 资源维护</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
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
          <p class="help mb-0">css/site.css 为全站自定义样式，不提供在线升级；其余文件均可从官方 CDN 安全升级。</p>
        </div>

        <div class="box">
          <h2 class="title is-5">CSS 本地库升级（Bulma）</h2>
          <p class="help mb-2">
            页面引用 CDN 的 bulma@1，加载失败时回退本地 css/bulma.min.css。
            此操作从 jsDelivr 重新拉取官方压缩包，校验通过后备份并覆盖本地文件，
            用于离线后备与安全修复。
          </p>
          <a class="button is-link" href="admin_res.asp?act=upg_css" onclick="return confirm('确认从 jsDelivr 拉取 bulma@1 并覆盖本地 css/bulma.min.css？（原文件自动备份）')">拉取并升级 Bulma 本地库</a>
        </div>

        <div class="box">
          <h2 class="title is-5">编辑器库升级（WangEditor-Next）</h2>
          <p class="help mb-2">
            页面当前引用版本：<strong><%=Server.HTMLEncode(pinVer)%></strong>（DocEdit.asp 中两处 CDN 引用，本地 vendor/wangeditor/ 为离线后备）。
            填入相同版本号可重拉修复本地文件；填入新版本号将同时更新本地文件与页面引用
            （跨大版本升级后请先实测编辑页功能）。
          </p>
          <form method="post" action="admin_res.asp?act=upg_edt" onsubmit="showPageLoading('正在拉取编辑器库…');">
            <div class="field is-grouped is-align-items-center">
              <div class="control">
                <input class="input" type="text" name="ver" value="<%=Server.HTMLEncode(pinVer)%>" placeholder="目标版本号" style="width:180px;" required>
              </div>
              <div class="control"><button class="button is-link" type="submit" onclick="return confirm('确认拉取指定版本的编辑器库并覆盖本地文件？版本号变化时将同步改写 DocEdit.asp 引用（均自动备份）。')">拉取并升级</button></div>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 那坡县融媒体中心</div></footer>
</body>
</html>
