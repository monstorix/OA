<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="md5.inc" -->
<%
' register.asp — 记者自助注册（公内网页面，无需登录）
' 约定：
'   1. 自助注册固定创建「记者」身份（编辑/管理员仍由管理员在用户管理中创建，
'      权限分离）；
'   2. 校验规则与 insert_user.asp/loginsave.asp 完全一致：用户名非空、≤20 字、
'      不得含 ' 与 &、全站唯一；密码 6-32 位，存储 PwHash(Trim(密码))
'      （bcrypt 渐进升级，legacy MD5 登录命中时自动重哈希）；
'   3. 密保问题为可选设置（推荐）：问题 + 答案成对写入，答案存储
'      UCase(MD5(NormAnswer(答案)))，与 findpass.asp 找回比对口径一致。
'      NormAnswer 归一化：转小写 + 去首尾空格 + 去全部半/全角空格。
'   4. pageTitle 由 conn.asp 统一声明（Option Explicit），本页不得重复 Dim。
If connReady = False Then
    Response.Redirect "install.asp"
    Response.End
End If

Dim name, pass, pass2, sqQ, sqQCustom, sqA
Dim msg, msgCls, okReg, strSql, rs, sqP, sqPresets

name = ""
sqQ = ""
sqQCustom = ""
msg = ""
msgCls = "is-success"
okReg = False

' 密保答案归一化（register/myinfo/findpass 三页口径一致）
Function NormAnswer(ByVal s)
    Dim t
    t = LCase(Trim(s & ""))
    t = Replace(t, " ", "")
    t = Replace(t, "　", "")
    NormAnswer = t
End Function

' SQL 字符串字面量安全化（\ 与 ' 均加倍后包引号）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    t = Replace(t, Chr(0), "")
    SqlStr = "'" & t & "'"
End Function

' 【G3DB 迁移】字面 SQL 查询统一经 Q()：G3DB 优先，失败回退 ADODB
' （SQL 文本两路完全一致；名称值经 SqlStr 转义）
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then Set r = conn.Execute(sql)
    Set Q = r
End Function

If Request.QueryString("doing") = "save" Then
    name = Trim(Request.Form("name") & "")
    pass = Request.Form("pass") & ""
    pass2 = Request.Form("pass2") & ""
    sqQ = Trim(Request.Form("sq_q") & "")
    sqQCustom = Trim(Request.Form("sq_q_custom") & "")
    sqA = Trim(Request.Form("sq_a") & "")
    ' 自定义问题时以自定义文本作为问题
    If sqQ = "custom" Then sqQ = sqQCustom

    If name = "" Then
        msg = "用户名不能为空"
        msgCls = "is-danger"
    ElseIf Len(name) > 20 Then
        msg = "用户名不能超过 20 字"
        msgCls = "is-danger"
    ElseIf InStr(name, "'") > 0 Or InStr(name, "&") > 0 Then
        msg = "用户名不能包含 ' 与 & 字符"
        msgCls = "is-danger"
    ElseIf Len(pass) < 6 Or Len(pass) > 32 Then
        msg = "密码必须为 6-32 位"
        msgCls = "is-danger"
    ElseIf pass <> pass2 Then
        msg = "两次输入的密码不一致"
        msgCls = "is-danger"
    ElseIf (sqQ <> "" Or sqA <> "") And sqQ = "" Then
        msg = "已填写密保答案：请选择或输入密保问题"
        msgCls = "is-danger"
    ElseIf (sqQ <> "" Or sqA <> "") And sqA = "" Then
        msg = "已选择密保问题：请填写密保答案"
        msgCls = "is-danger"
    ElseIf sqQ <> "" And (Len(sqQ) < 2 Or Len(sqQ) > 50) Then
        msg = "密保问题须为 2-50 字"
        msgCls = "is-danger"
    Else
        ' 用户名全站唯一（先查后插，数据库无唯一索引，与 insert_user 同口径）
        Set rs = Q("SELECT COUNT(*) AS cnt FROM oauser WHERE username=" & SqlStr(name))
        If CLng(rs("cnt") & "") > 0 Then
            msg = "该用户名已存在，请换一个或直接登录"
            msgCls = "is-danger"
        Else
            strSql = "INSERT INTO oauser (urole, username, password, sec_q, sec_a) VALUES (" & _
                     SqlStr("记者") & ", " & SqlStr(name) & ", " & SqlStr(PwHash(Trim(pass))) & ", " & _
                     IIf(sqQ <> "", SqlStr(sqQ), "NULL") & ", " & _
                     IIf(sqQ <> "", SqlStr(UCase(md5(NormAnswer(sqA)))), "NULL") & ")"
            On Error Resume Next
            ' 【G3DB 迁移】INSERT 保持同一字面 SQL 文本（IIf 构造 NULL 两路语义
            ' 一致），g3.Exec 下发同文，失败回退 ADODB
            Dim regOk
            regOk = False
            If g3Ready Then
                g3.Exec strSql
                If Err.Number = 0 Then
                    regOk = True
                Else
                    Err.Clear
                End If
            End If
            If Not regOk Then conn.Execute strSql
            If Err.Number <> 0 Then
                msg = "注册写入失败：" & Err.Description
                msgCls = "is-danger"
                Err.Clear
            Else
                okReg = True
                msg = "注册成功！账号「" & name & "」已创建（记者身份），请使用该用户名登录。"
            End If
            On Error GoTo 0
        End If
        rs.Close
        Set rs = Nothing
    End If
End If

' 此后仅渲染静态表单：释放连接
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
%>
<!--#include file="siteinfo.asp"-->
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "记者注册 - " & SITE_NAME %>
<!--#include file="pagehead.asp"-->
</head>
<body>
<!--#include file="pageload.asp"-->
<section class="hero is-fullheight is-link is-bold">
  <div class="hero-head">
    <nav class="navbar">
      <div class="container">
        <div class="navbar-brand"><span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span></div>
      </div>
    </nav>
  </div>
  <div class="hero-body">
    <div class="container">
      <div class="columns is-centered">
        <div class="column is-6-tablet is-5-desktop">
          <div class="box">
            <h1 class="title is-4 has-text-centered has-text-grey-darker">记者注册</h1>
            <p class="help has-text-centered">仅用于<b>记者</b>账号自助注册；编辑 / 管理员账号请联系管理员创建。</p>
            <hr class="my-2">
<%If okReg Then%>
            <div class="notification is-success is-light py-2"><%=Server.HTMLEncode(msg)%></div>
            <div class="has-text-centered mt-3">
              <a class="button is-link" href="login.asp">
                <span class="icon is-small"><i data-lucide="log-in"></i></span><span>前往登录</span>
              </a>
            </div>
<%Else%>
    <%If msg <> "" Then%>
            <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
            <form method="post" action="register.asp?doing=save" onsubmit="showPageLoading('正在提交注册…');">
              <div class="field">
                <label class="label is-small" for="reg-name">用户名</label>
                <div class="control"><input class="input is-small" type="text" id="reg-name" name="name" maxlength="20" value="<%=Server.HTMLEncode(name)%>" placeholder="2-20 字，登录用" autocomplete="username" required></div>
              </div>
              <div class="field">
                <label class="label is-small" for="reg-pass">密码</label>
                <div class="control"><input class="input is-small" type="password" id="reg-pass" name="pass" maxlength="32" placeholder="6-32 位" autocomplete="new-password" required></div>
              </div>
              <div class="field">
                <label class="label is-small" for="reg-pass2">确认密码</label>
                <div class="control"><input class="input is-small" type="password" id="reg-pass2" name="pass2" maxlength="32" autocomplete="new-password" required></div>
              </div>

              <p class="heading mt-4 mb-1">密保设置 <span class="tag is-info is-light">推荐</span></p>
              <p class="help mb-2">设置后忘记密码时可在登录页自助找回；跳过则需联系管理员重置密码。</p>
              <div class="field">
                <label class="label is-small" for="sq_q">密保问题</label>
                <div class="control">
                  <div class="select is-small is-fullwidth">
                    <select id="sq_q" name="sq_q" data-custom-target="sqCustomWrap">
                    <option value="">不设置（可稍后在个人信息中完善）</option>
<%
Dim sqPresets, sqP
sqPresets = Array("您就读的小学全称是什么？", "您母亲的名字是什么？", "您出生的城市是哪里？", "您第一辆自行车的品牌是什么？", "您小学班主任的姓名是什么？")
For Each sqP In sqPresets
%>
                    <option value="<%=Server.HTMLEncode(sqP)%>"<%If sqQ = sqP Then%> selected<%End If%>><%=Server.HTMLEncode(sqP)%></option>
<%
Next
%>
                    <option value="custom"<%If sqQ <> "" And sqQCustom <> "" Then%> selected<%End If%>>自定义问题…</option>
                  </select>
                  </div>
                </div>
              </div>
              <div class="field" id="sqCustomWrap" style="display:none;">
                <label class="label is-small" for="sq_q_custom">自定义问题</label>
                <div class="control"><input class="input is-small" type="text" id="sq_q_custom" name="sq_q_custom" maxlength="50" value="<%=Server.HTMLEncode(sqQCustom)%>" placeholder="2-50 字"></div>
              </div>
              <div class="field">
                <label class="label is-small" for="sq_a">密保答案</label>
                <div class="control"><input class="input is-small" type="text" id="sq_a" name="sq_a" maxlength="50" value="<%=Server.HTMLEncode(sqA)%>" placeholder="找回密码时需回答此问题" autocomplete="off"></div>
              </div>

              <button class="button is-link is-fullwidth mt-3" type="submit">
                <span class="icon is-small"><i data-lucide="user-plus"></i></span><span>注 册</span>
              </button>
              <p class="help has-text-centered mt-2">已有账号？<a href="login.asp">直接登录</a></p>
            </form>
<%End If%>
          </div>
        </div>
      </div>
    </div>
  </div>
  <div class="hero-foot">
    <div class="content has-text-centered has-text-white-ter pb-3">© 2026 <%=Server.HTMLEncode(SITE_NAME)%></div>
  </div>
</section>

</body>
</html>

