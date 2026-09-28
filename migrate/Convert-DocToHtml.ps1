#=====================================================================
# Convert-DocToHtml.ps1
# 批量: .doc -> 接受修订/处理批注 -> 筛选HTML -> 清洗为片段 -> MariaDB导入SQL
# 环境: Windows + 已安装Word(2007+), PowerShell 3.0+
#       若使用-Import, mysql.exe需在PATH中(或在脚本内改为完整路径)
#=====================================================================
param(
    [string]$SourceDir  = "D:\Migrate\ExportedFiles",      # .doc所在目录
    [string]$WorkDir    = "D:\Migrate\doc_work",        # 中间HTML与日志目录
    [string]$OutSql     = "D:\Migrate\import_doccontent.sql",
    [string]$DbHost     = "127.0.0.1",
    [int]   $DbPort     = 3306,
    [string]$DbName     = "gjxt",
    [string]$DbUser     = "root",
    [string]$DbPass     = '',                   # 口令不写在此处: 优先环境变量 MYSQL_PWD(工具包调用前设置), 或临时用 -DbPass 传入
    [string]$TableName  = "doc_old",
    [int]   $BatchRows  = 200,                  # 每条INSERT打包的行数
    [int]   $Limit      = 0,                    # 只处理前N个文件(试跑用), 0=全部
    [int]   $Partition  = 0,                    # 并行分片编号(从0开始)
    [int]   $Partitions = 1,                    # 并行分片总数
    [int]   $RestartEvery = 500,                # 每处理N份重启一次Word实例
    [string]$SofficePath = "C:\Program Files\LibreOffice\program\soffice.exe",  # 后备转换器, 未装LibreOffice会自动跳过第二通道
    [int]   $LoTimeoutSec = 120,                # 单个文件LibreOffice转换超时(秒)
    [switch]$MergeOnly,                         # 并入模式: 仅UPDATE目标表中已存在的ID, 禁止产生新行
    [string]$TargetTable = '',                  # 并入模式的目标表名(现有业务表); 留空则用-TableName
    [switch]$Import,                            # 生成SQL后立即导入
    [switch]$KeepCommentText,                  # 把批注文字以红色【批注:..】并入正文
    [string]$SkipList   = ''                   # 断点续跑: 文件内每行一个 ID, 命中的源文件跳过(由迁移工具包按"目标表已有正文"生成)
)


 $ErrorActionPreference = 'Stop'

 # [修复] 本脚本依赖 Windows PowerShell 的 COM 适配器, 不能用 pwsh(7.x) 运行
if ($PSVersionTable.PSEdition -eq 'Core') {
    throw '请用 Windows PowerShell 5.1 运行本脚本(powershell.exe -File ...), 不要使用 pwsh'
}

#---------------------------- 工具函数 ----------------------------
function Write-Log([string]$msg) {
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

# 读HTML: 优先UTF-8严格解码, 失败则回退系统ANSI(中文系统=GBK/936)
function Read-HtmlText([string]$path) {
    $bytes = [System.IO.File]::ReadAllBytes($path)
    try   { return (New-Object System.Text.UTF8Encoding($false, $true)).GetString($bytes) }
    catch { return [System.Text.Encoding]::GetEncoding(0).GetString($bytes) }
}

# 清洗style属性: 去掉mso-*声明, 若无剩余则整个属性移除
function Clean-StyleAttr([string]$style) {
    $keep = @($style -split ';' | ForEach-Object { $_.Trim() } |
              Where-Object { $_ -ne '' -and $_ -notmatch '^(?i)mso-' })
    if ($keep.Count -eq 0) { return '' }
    return ' style="' + ($keep -join ';') + '"'
}

# 筛选HTML -> 无头正文片段
function ConvertTo-Fragment([string]$htmlPath) {
    $html = Read-HtmlText $htmlPath
    if ($html -match '(?is)<body[^>]*>(.*)</body>') { $t = $Matches[1] } else { $t = $html }

    # Word条件注释(列表项目符号占位等)、空o:p、残留头元素
    $t = [regex]::Replace($t, '(?is)<!--\[if [^\]]*\]>.*?<!\[endif\]-->', '')
    $t = $t -replace '<!\[if [^\]]*\]>', '' -replace '<!\[endif\]>', ''
    $t = [regex]::Replace($t, '(?is)<(style|script|xml)\b[^>]*>.*?</\1\s*>', '')
    $t = [regex]::Replace($t, '(?is)<(meta|link)\b[^>]*/?>', '')
    $t = $t -replace '<\?xml[^>]*\?>', ''
    $t = $t -replace '</?o:p>', ''

    # 去掉 class / lang 属性
    $t = [regex]::Replace($t, '\s(?:class|lang)\s*=\s*("[^"]*"|''[^'']*''|[^\s>]+)', '')

    # style属性中剔除 mso-* 声明(保留text-align/font-family/font-size等真实样式)
    $t = [regex]::Replace($t, '(?i)\sstyle\s*=\s*"([^"]*)"', { param($m) Clean-StyleAttr $m.Groups[1].Value })
    $t = [regex]::Replace($t, "(?i)\sstyle\s*=\s*'([^']*)'", { param($m) Clean-StyleAttr $m.Groups[1].Value })

    $t = $t -replace '<span></span>', ''
    return $t.Trim()
}

# MySQL字符串字面量转义
function ConvertTo-MysqlLiteral([string]$s) {
    $x = $s.Replace('\', '\\').Replace("'", "\'")
    $x = $x.Replace([string][char]0, '\0').Replace([string][char]26, '\Z')
    $x = $x.Replace("`r`n", '\n').Replace("`n", '\n').Replace("`r", '\n')
    return "'" + $x + "'"
}

# mysql.exe路径(全脚本唯一配置点; 不在PATH时改为完整路径)
 $script:MysqlExe = 'mysql'

# 口令统一入口: 优先环境变量 MYSQL_PWD(迁移工具包在调用前设置), 其次 -DbPass 参数。
# 两者都缺失时给出明确提示——否则 mysql 会弹出交互式口令提示, 在批处理里表现为"卡住"。
function Set-MysqlPwd {
    if ($DbPass -ne '') { $env:MYSQL_PWD = $DbPass }
    if (-not $env:MYSQL_PWD) {
        throw '未提供数据库口令: 请先 set MYSQL_PWD=你的口令 (迁移工具包会自动设置), 或运行时加 -DbPass "..."'
    }
}

# mysql调用统一封装。
# [根因] Windows PowerShell 5.1下, 原生命令stderr无论重定向到何处(&1/文件/$null),
# 每行都先被包装为ErrorRecord进入错误流; 脚本级 $ErrorActionPreference='Stop'
# 会把第一行stderr(哪怕是普通WARNING, 如 --ssl-verify-server-cert 提示)升级为
# 终止性NativeCommandError。上一版"2>临时文件"只换了目标, 未绕开该机制。
# [修复] 调用期间局部降EAP为Continue, stderr行正常写入临时文件; 成败只以
# ExitCode判定, stderr仅作失败诊断, 成功时的警告仅记录不中断。
function Invoke-MysqlQuery {
    param([string[]]$QueryArgs)
    if (-not (Get-Command $script:MysqlExe -ErrorAction SilentlyContinue)) {
        throw ('找不到mysql.exe, 请将 $script:MysqlExe 配置为完整路径: ' + $script:MysqlExe)
    }
    Set-MysqlPwd                             # [补漏] 认证统一在此设置, 调用方无需重复
    $errFile = [System.IO.Path]::GetTempFileName()
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'      # [关键] stderr→ErrorRecord不再被Stop升级
    try {
        $out = & $script:MysqlExe @QueryArgs 2> $errFile
        [int]$code = $LASTEXITCODE
        [string]$stderrText = ''
        try { $stderrText = ((Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue) -join ' ').Trim() } catch {}
        if ($code -eq 0 -and $stderrText -ne '') {
            # 走到这里说明调用成功、警告已被无害化, 仅留痕不中断
            [string]$first = ($stderrText -split "`n")[0]
            if ($first.Length -gt 200) { $first = $first.Substring(0, 200) }
            Write-Log ('[mysql警告-已忽略] ' + $first)
        }
        return [pscustomobject]@{ ExitCode = $code; StdOut = @($out); StdErr = $stderrText }
    }
    finally {
        $ErrorActionPreference = $prevEap    # 恢复脚本级Stop策略
        try { Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue } catch {}
    }
}

# ID归一化: 纯数字去前导零, 避免文件名"0123"与表中"123"错配
function Get-NormId([string]$id) {
    $t = $id.Trim()
    if ($t -match '^\d+$') { return ([string][decimal]$t) }
    return $t
}

# 从目标表现拉全部ID(并入模式预检依据; 需本机可连库)
function Get-TargetIds {
    param([string]$Table)
    $r = Invoke-MysqlQuery -QueryArgs @('-N','-B','--default-character-set=utf8mb4',
             ('-h' + $DbHost), ('-P' + [string]$DbPort), ('-u' + $DbUser),
             $DbName, '-e', ('SELECT ID FROM ' + $Table))
    if ($r.ExitCode -ne 0) {
        # [修复] 现在能看到mysql的真实错误文本(Access denied/Unknown table等)
        throw ('读取目标表ID失败(mysql exit=' + $r.ExitCode + '): ' + $r.StdErr)
    }
    $set = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($line in $r.StdOut) {
        if ($line -is [System.Management.Automation.ErrorRecord]) { continue }  # 双保险
        [string]$s = ([string]$line).Trim()
        if ($s -ne '' -and -not $s.StartsWith('mysql:')) { [void]$set.Add((Get-NormId $s)) }
    }
    return ,$set
}

# 统一入库口: 预检→转义→进缓冲(两个转换通道都改调此函数)
function Add-ToBuffer {
    param([string]$Id, [string]$Fragment)
    if ($MergeOnly) {
        [string]$norm = Get-NormId $Id
        if (-not $script:TargetIds.Contains($norm)) {
            $script:Orphans.Add($Id)
            Write-Log ('[并入跳过] ID=' + $Id + ' 不存在于目标表, 不生成SQL(见孤儿清单)')
            return
        }
        [string]$idLit = if ($Id -match '^\d+$') { [string][decimal]$norm } else { ConvertTo-MysqlLiteral $Id }
    } else {
        [string]$idLit = if ($Id -match '^\d+$') { [string][decimal](Get-NormId $Id) } else { ConvertTo-MysqlLiteral $Id }
    }
    $script:Buffer.Add([pscustomobject]@{ Id = $idLit; C = (ConvertTo-MysqlLiteral $Fragment) })
    $script:Queued++
    if ($script:Buffer.Count -ge $BatchRows) { Flush-Batch }
}

function Flush-Batch {
    if ($script:Buffer.Count -eq 0) { return }
    $script:Sql.WriteLine('START TRANSACTION;')
    if ($MergeOnly) {
        # 并入模式: 仅UPDATE, 物理上不可能新增行
        foreach ($r in $script:Buffer) {
            $script:Sql.WriteLine('UPDATE ' + $script:SqlTable + ' SET DocContent = ' + $r.C + ' WHERE ID = ' + $r.Id + ';')
        }
    }
    else {
        $script:Sql.WriteLine('INSERT INTO ' + $TableName + ' (ID, DocContent) VALUES')
        $script:Sql.WriteLine((($script:Buffer | ForEach-Object { '(' + $_.Id + ', ' + $_.C + ')' }) -join ",`n"))
        $script:Sql.WriteLine('ON DUPLICATE KEY UPDATE DocContent = VALUES(DocContent);')
    }
    $script:Sql.WriteLine('COMMIT;')
    $script:Buffer.Clear()
}

# 按统一配置创建Word实例(便于中途重启)
function New-WordInstance {
    try { $w = New-Object -ComObject Word.Application }
    catch { throw ('无法启动Word COM: ' + $_.Exception.Message) }
    $w.Visible = $false
    $w.DisplayAlerts = 0
    try { $w.AutomationSecurity = 3 } catch {}
    try {
        $w.Options.CheckSpellingAsYouType = $false
        $w.Options.CheckGrammarAsYouType  = $false
    } catch {}
    return $w
}

# 打开文档: 封装6参数[ref]调用; 第5参=打开密码(空), 第6参=哑修改密码(跳过"修改密码"提示)
function Open-Doc {
    param([string]$Path, [bool]$ReadOnly)
    [string]$p  = $Path
    [bool]  $ro = $ReadOnly
    [bool]  $cf = $false
    [bool]  $ar = $false
    [string]$op = ''
    [string]$wp = 'X19DUMMY'
    return $script:Word.Documents.Open([ref]$p, [ref]$cf, [ref]$ro, [ref]$ar, [ref]$op, [ref]$wp)
}

# 去除"限制编辑"保护: 返回$true=已无保护
# 核心路径: 直接改写ProtectionType属性(Word对象模型不校验密码的经典路径)
function Remove-DocProtection {
    param([object]$Doc, [string]$DocName = '')
    [int]$pt = 0
    try   { $pt = $Doc.ProtectionType }
    catch { return $true }                       # 属性不可读: 交给后续步骤按阶段报错
    if ($pt -eq $script:noProt) { return $true } # 本来就无保护
    Write-Log ('[受保护] ' + $DocName + ' 检测到限制编辑(类型代码' + $pt + '), 尝试无密码解除 ...')
    try { $Doc.ProtectionType = $script:noProt } catch {}
    try   { $pt = $Doc.ProtectionType } catch { return $true }
    if ($pt -eq $script:noProt) { Write-Log ('[受保护] ' + $DocName + ' 已解除'); return $true }
    # 兜底: 空密码+常见弱口令逐个尝试Unprotect
    foreach ($pw in @('', '123', '1234', '123456', '0000', '8888', '000000')) {
        try {
            [string]$s = $pw
            $Doc.Unprotect($s)
        } catch { continue }
        try   { $pt = $Doc.ProtectionType } catch { return $true }
        if ($pt -eq $script:noProt) { Write-Log ('[受保护] ' + $DocName + ' 已解除(弱口令)'); return $true }
    }
    return $false
}

# LibreOffice无头转换: .doc -> html(输出与源同名, 落在OutDir)
function Invoke-LibreOfficeHtml {
    param([string]$SrcPath, [string]$OutDir, [string]$Soffice, [string]$ProfileDir, [int]$TimeoutSec)
    [string]$profUri = 'file:///' + (($ProfileDir -replace '\\', '/') -replace ' ', '%20')
    [string]$argLine = '--headless --norestore --invisible --nolockcheck ' +
                       '-env:UserInstallation="{0}" --convert-to html --outdir "{1}" "{2}"' -f
                       $profUri, $OutDir, $SrcPath
    $p = Start-Process -FilePath $Soffice -ArgumentList $argLine -PassThru -WindowStyle Hidden
    if (-not $p.WaitForExit($TimeoutSec * 1000)) {
        try { $p.Kill() } catch {}
        throw ('LibreOffice转换超时(>' + $TimeoutSec + 's)')
    }
}

#---------------------------- 主流程 ----------------------------
if (-not (Test-Path -LiteralPath $SourceDir)) { throw "源目录不存在: $SourceDir" }
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
 $script:LogFile = Join-Path $WorkDir ('convert_p{0}.log' -f $Partition)

 $all = @(Get-ChildItem -LiteralPath $SourceDir -File |
         Where-Object { $_.Extension -ieq '.doc' -and -not $_.Name.StartsWith('~') } |
         Sort-Object Name)
 $files = @()
for ($i = $Partition; $i -lt $all.Count; $i += $Partitions) { $files += $all[$i] }
if ($Limit -gt 0 -and $Limit -lt $files.Count) { $files = $files[0..($Limit - 1)] }

# ---- 断点续跑: 按"跳过清单"剔除已完成的文件(清单由迁移工具包按目标表已有正文生成) ----
if ($SkipList -ne '' -and (Test-Path -LiteralPath $SkipList)) {
    $skipSet = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($ln in (Get-Content -LiteralPath $SkipList -ErrorAction SilentlyContinue)) {
        [string]$t = ('' + $ln).Trim()
        if ($t -ne '') { [void]$skipSet.Add((Get-NormId $t)) }
    }
    [int]$beforeSkip = $files.Count
    $files = @($files | Where-Object {
        -not $skipSet.Contains((Get-NormId ([System.IO.Path]::GetFileNameWithoutExtension($_.Name))))
    })
    Write-Log ('断点续跑: 跳过清单 {0} 条, 本次待处理 {1}/{2}' -f $skipSet.Count, $files.Count, $beforeSkip)
}


 $total = $files.Count
Write-Log ("开始: 源={0} 待处理={1} (分片 {2}/{3})" -f $SourceDir, $total, $Partition, $Partitions)
if ($total -eq 0) { Write-Log '无文件可处理'; return }

 $script:Buffer   = New-Object 'System.Collections.Generic.List[object]'
 $script:Queued   = 0
 $script:Orphans  = New-Object 'System.Collections.Generic.List[string]'
 $script:SqlTable = $TableName
 $script:Sql = New-Object System.IO.StreamWriter($OutSql, $false,
                 (New-Object System.Text.UTF8Encoding($false)))
 $script:Sql.WriteLine('SET NAMES utf8mb4;')

# 并入模式预检: 拉取目标表现有ID, 后续SQL只针对这些ID生成
if ($MergeOnly) {
    $script:SqlTable  = if ($TargetTable -ne '') { $TargetTable } else { $TableName }
    $script:TargetIds = Get-TargetIds -Table $script:SqlTable
    Write-Log ('并入模式: 目标表=' + $script:SqlTable + ' 现有记录=' + $script:TargetIds.Count + ' 条; SQL将仅含UPDATE语句')
}
 $script:Sql.WriteLine('SET NAMES utf8mb4;')

# ---- COM实参/常量: 先落强类型变量 ----
[bool]$noConfirm = $false
[bool]$noRecent  = $false
[int] $fmtHtml   = 10        # wdFormatFilteredHTML
[int] $fmtDoc    = 0         # wdFormatDocument(Word 97-2003 .doc), 临时副本用
[int] $doNotSave = 0         # wdDoNotSaveChanges
[int] $firstIdx  = 1
[int] $noProt    = -1        # wdNoProtection
[int] $sinceRestart = 0
 $quarantineFile = Join-Path $WorkDir ('quarantine_p{0}.txt' -f $Partition)

 $word = $null
 $ok = 0; $fail = 0; $okLo = 0; $failLo = 0
 $failedFiles = New-Object 'System.Collections.Generic.List[object]'
 $sw = [System.Diagnostics.Stopwatch]::StartNew()

try {
    # ================= 第一通道: Word COM =================
    try { $word = New-WordInstance }
    catch { throw ('无法启动Word COM, 请确认已安装Microsoft Word: ' + $_.Exception.Message) }

    try {
        $n = 0
        foreach ($f in $files) {
            $n++
            [string]$srcPath  = $f.FullName
            [string]$srcName  = $f.Name
            [string]$id       = [System.IO.Path]::GetFileNameWithoutExtension($srcName)
            [string]$htmlPath = Join-Path $WorkDir ($id + '.html')
            [string]$tempDoc  = Join-Path $WorkDir ('_tmp_' + $id + '.doc')
            $doc = $null
            [string]$step = 'OPEN'
            [bool]  $roOpen = $false
            try {
                # ---- 打开: 优先可写(哑修改密码跳过"修改密码"提示); 失败再只读重试 ----
                try { $doc = Open-Doc -Path $srcPath -ReadOnly $false }
                catch {
                    [string]$err1 = $_.Exception.Message
                    $step = 'OPEN(只读回退)'
                    try   { $doc = Open-Doc -Path $srcPath -ReadOnly $true; $roOpen = $true }
                    catch { throw ('打开失败[可写: ' + $err1 + ' | 只读: ' + $_.Exception.Message + ']') }
                }

                if ($null -eq $doc) {
                    [object]$pvList = $word.ProtectedViewWindows
                    if ($null -ne $pvList -and $pvList.Count -gt 0) {
                        [object]$pv = $pvList.Item($firstIdx)
                        if ($null -ne $pv) { $doc = $pv.Edit(); $roOpen = $false }
                    }
                }
                if ($null -eq $doc) { throw 'Open返回null(受保护视图/加密/损坏/被占用)' }

                $step = 'PROBE'
                try { [void]$doc.Name }
                catch { throw ('文档对象不可用: ' + $_.Exception.Message) }

                # ---- 只读打开的文档: 另存临时.doc副本(剥离写保护标记)后以可写重开 ----
                #      ("限制编辑"标记会随副本带入, 由下方去保护步骤处理)
                if ($roOpen) {
                    $step = 'TEMP-COPY'
                    $doc.SaveAs([ref]$tempDoc, [ref]$fmtDoc)
                    $doc.Close([ref]$doNotSave)
                    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
                    $doc = $null
                    try { $doc = Open-Doc -Path $tempDoc -ReadOnly $false }
                    catch { throw ('临时副本无法可写打开: ' + $_.Exception.Message) }
                    try { [void]$doc.Name }
                    catch { throw ('临时副本对象不可用: ' + $_.Exception.Message) }
                }

                # ---- [后备核心] 无密码去除"限制编辑"保护 ----
                $step = 'UNPROTECT'
                if (-not (Remove-DocProtection -Doc $doc -DocName $srcName)) {
                    throw '限制编辑保护无法程序化去除(疑似IRM权限管理)'
                }

                # ---- 1. 应用全部修订 ----
                $step = 'REVISIONS'
                [object]$revs = $doc.Revisions
                if ($null -eq $revs) { throw '无法获取Revisions集合' }
                [int]$revCount = $revs.Count
                if ($revCount -gt 0) { $revs.AcceptAll() }

                # ---- 2. 批注处理 ----
                $step = 'COMMENTS'
                [object]$cms = $doc.Comments
                if ($null -ne $cms) {
                    [int]$cmtCount = $cms.Count
                    for ([int]$ci = $cmtCount; $ci -ge 1; $ci--) {
                        [object]$cm = $cms.Item([int]$ci)
                        if ($null -eq $cm) { continue }
                        if ($KeepCommentText) {
                            [object]$rng = $cm.Scope
                            if ($null -ne $rng) {
                                [void]$rng.InsertAfter('【批注:' + $cm.Range.Text + '】')
                                $rng.Font.Color = [int]255
                            }
                        }
                        [void]$cm.Delete()
                    }
                }

                # ---- 3. 另存为"筛选过的HTML" ----
                $step = 'SAVEAS'
                try { $doc.WebOptions.Encoding = [int]65001 } catch {}
                $doc.SaveAs([ref]$htmlPath, [ref]$fmtHtml)

                $step = 'CLOSE'
                $doc.Close([ref]$doNotSave)
                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
                $doc = $null
                if (Test-Path -LiteralPath $tempDoc) { try { Remove-Item -LiteralPath $tempDoc -Force } catch {} }

                # ---- 4. 清洗为片段, 写入SQL缓冲 ----
                $step = 'CLEAN'
               [string]$frag = ConvertTo-Fragment $htmlPath
                $step = 'SQL'
                Add-ToBuffer -Id $id -Fragment $frag

                $ok++
                if ($n % 50 -eq 0 -or $n -eq $total) {
                    $eta = [TimeSpan]::FromSeconds($sw.Elapsed.TotalSeconds / $n * ($total - $n))
                    Write-Log ("进度 {0}/{1}  成功={2} 失败={3}  已用={4:hh\:mm\:ss} 预计剩余={5:hh\:mm\:ss}" -f
                                $n, $total, $ok, $fail, $sw.Elapsed, $eta)
                }
            }
            catch {
                $fail++
                Write-Log ("[失败] {0} @ {1} -> {2}" -f $srcName, $step, $_.Exception.Message)
                $failedFiles.Add([pscustomobject]@{ Path=$srcPath; Name=$srcName; Id=$id; Step=$step; Reason=$_.Exception.Message })
                try {
                    while ($word.Documents.Count -gt 0) {
                        [object]$d = $word.Documents.Item($firstIdx)
                        if ($null -eq $d) { break }
                        $d.Close([ref]$doNotSave)
                    }
                } catch {}
                try {
                    [object]$pvList = $word.ProtectedViewWindows
                    while ($null -ne $pvList -and $pvList.Count -gt 0) {
                        [object]$pv = $pvList.Item($firstIdx)
                        if ($null -eq $pv) { break }
                        [void]$pv.Close()
                    }
                } catch {}
                if (Test-Path -LiteralPath $tempDoc) { try { Remove-Item -LiteralPath $tempDoc -Force -ErrorAction SilentlyContinue } catch {} }
            }
            finally { $doc = $null }

            # 定期重启Word实例
            $sinceRestart++
            if ($sinceRestart -ge $RestartEvery -and $n -lt $total) {
                Write-Log ('已连续处理' + $sinceRestart + '份, 重启Word实例 ...')
                try { $word.Quit() } catch {}
                try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) } catch {}
                $word = $null
                [GC]::Collect(); [GC]::WaitForPendingFinalizers()
                $word = New-WordInstance
                $sinceRestart = 0
            }
        }
    }
    finally {
        if ($word -ne $null) {
            try { $word.Quit() } catch {}
            try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) } catch {}
        }
        [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    }

    # ================= 第二通道: LibreOffice后备转换 =================
    if ($failedFiles.Count -gt 0) {
        [bool]$hasLo = ($SofficePath -ne '' -and (Test-Path -LiteralPath $SofficePath))
        if (-not $hasLo) {
            Write-Log ('后备通道不可用(未找到 ' + $SofficePath + '), ' + $failedFiles.Count + ' 个失败文件将进入隔离清单')
        } else {
            Write-Log ('进入后备通道: LibreOffice转换 ' + $failedFiles.Count + ' 个失败文件 ...')
        }
        foreach ($it in $failedFiles) {
            [string]$id2       = $it.Id
            [string]$src2      = $it.Path
            [string]$nm2       = $it.Name
            [string]$htmlPath2 = Join-Path $WorkDir ($id2 + '.html')
            try {
                if (-not $hasLo) { throw '后备转换器未安装/路径无效' }
                if (Test-Path -LiteralPath $htmlPath2) { Remove-Item -LiteralPath $htmlPath2 -Force }
                Invoke-LibreOfficeHtml -SrcPath $src2 -OutDir $WorkDir -Soffice $SofficePath `
                    -ProfileDir (Join-Path $WorkDir ('lo_profile_p' + $Partition)) -TimeoutSec $LoTimeoutSec
                if (-not (Test-Path -LiteralPath $htmlPath2)) { throw '未生成HTML(文件可能已加密或损坏)' }
                [string]$frag2 = ConvertTo-Fragment $htmlPath2
                Add-ToBuffer -Id $id2 -Fragment $frag2
                $okLo++
                Write-Log ('[后备] 成功: ' + $nm2)
            }
            catch {
                $failLo++
                Write-Log ('[隔离] ' + $nm2 + ' -> ' + $_.Exception.Message + ' (Word通道原因: ' + $it.Step + ')')
                Add-Content -LiteralPath $quarantineFile -Value ($src2 + "`t" + $_.Exception.Message) -Encoding UTF8
            }
        }
    }
}
finally {
    Flush-Batch
    $script:Sql.Close()
}

# 清理残留临时副本
Get-ChildItem -LiteralPath $WorkDir -Filter '_tmp_*.doc' -File -ErrorAction SilentlyContinue |
    ForEach-Object { try { Remove-Item -LiteralPath $_.FullName -Force } catch {} }

 $sw.Stop()
Write-Log ('结束: Word成功={0} 后备成功={1} 隔离={2} 用时={3:hh\:mm\:ss} SQL={4}' -f
            $ok, $okLo, $failLo, $sw.Elapsed, $OutSql)
if ($failLo -gt 0) { Write-Log ('隔离清单(含原因): ' + $quarantineFile) }

#---------------------------- 导入 ----------------------------
if ($Import) {
    $mysqlExe = $script:MysqlExe    # 与预检共用同一配置点   # 不在PATH时改为完整路径, 如 'C:\Program Files\MariaDB 10.6\bin\mysql.exe'
    Set-MysqlPwd
    [string]$importErrLog = Join-Path $WorkDir ('import_p{0}_stderr.log' -f $Partition)
    $cmd = '{0} --default-character-set=utf8mb4 --max-allowed-packet=256M -h{1} -P{2} -u{3} {4} < "{5}" 2> "{6}"' -f
           $mysqlExe, $DbHost, $DbPort, $DbUser, $DbName, $OutSql, $importErrLog
    Write-Log '开始导入MariaDB ...'
    cmd /c $cmd
    if ($LASTEXITCODE -eq 0) {
        Write-Log '导入完成'
        if ($MergeOnly) {
            $audit = ("SELECT 'rows_total', COUNT(*) FROM {0} UNION ALL " +
                      "SELECT 'rows_doccontent_null', IFNULL(SUM(DocContent IS NULL),0) FROM {0};") -f $script:SqlTable
            $out2 = & $mysqlExe -N -B '--default-character-set=utf8mb4' ('-h' + $DbHost) `
                        ('-P' + [string]$DbPort) ('-u' + $DbUser) $DbName -e $audit
            Write-Log ('合并后审计: ' + (($out2 | ForEach-Object { [string]$_ }) -join ' | '))
            Write-Log ('对账: 应并入=' + $script:Queued + '  孤儿跳过=' + $script:Orphans.Count)
        }
    }
        else {
        [string]$impErr = ''
        try { $impErr = ((Get-Content -LiteralPath $importErrLog -ErrorAction SilentlyContinue) -join ' ').Trim() } catch {}
        Write-Log ('导入失败, mysql退出码=' + $LASTEXITCODE + ' stderr: ' + $impErr)
    }
}

 $sw.Stop()
if ($MergeOnly) {
            $audit = ("SELECT 'rows_total', COUNT(*) FROM {0} UNION ALL " +
                      "SELECT 'rows_doccontent_null', IFNULL(SUM(DocContent IS NULL),0) FROM {0};") -f $script:SqlTable
            $r2 = Invoke-MysqlQuery -QueryArgs @('-N','-B','--default-character-set=utf8mb4',
                     ('-h' + $DbHost), ('-P' + [string]$DbPort), ('-u' + $DbUser), $DbName, '-e', $audit)
            if ($r2.ExitCode -eq 0) {
                Write-Log ('合并后审计: ' + (($r2.StdOut | ForEach-Object { [string]$_ }) -join ' | '))
            } else {
                Write-Log ('审计查询失败(mysql exit=' + $r2.ExitCode + '): ' + $r2.StdErr)
            }
            Write-Log ('对账: 应并入=' + $script:Queued + '  孤儿跳过=' + $script:Orphans.Count)
}
Write-Log ('结束: 成功={0} 失败={1} 用时={2:hh\:mm\:ss} SQL={3}' -f $ok, $fail, $sw.Elapsed, $OutSql)
if ($fail -gt 0) { Write-Log '存在失败文件, 见日志[失败]条目; 修复后重跑即可(导入语句幂等)' }
