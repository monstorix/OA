<#
.SYNOPSIS
  旧系统迁移工具包 · 编排器（Windows PowerShell 5.1）

.DESCRIPTION
  把"旧系统 Access 库 → 本系统 doc_old → doc"这条链收拢成一个入口。
  重活（Word COM 转换）仍由 Convert-DocToHtml.ps1 完成，本脚本负责：
    · 单一配置（migrate.config.ini）与单一入口（migrate.cmd）
    · 预检：PowerShell/Word/mysql/路径/目标表/VBA 常量一致性
    · 元数据装载（ExportDocMeta.bas 产物 → doc_old）
    · 正文转换编排（含断点续跑与多分片）
    · 统一报告与对账

  用法：
    migrate.cmd check     预检（不改任何数据，先跑这个）
    migrate.cmd meta      装载元数据（第 ③ 步产物）
    migrate.cmd convert   转换正文（第 ⑤ 步，可重复执行/断点续跑）
    migrate.cmd report    汇总报告
    migrate.cmd all       check → meta → convert → report

  可选参数：-Limit N（试跑前 N 个文件） -Partitions N（临时改并行分片） -NoResume（全量重跑）
  口令：环境变量 MYSQL_PWD（优先）或 MIGRATE_DBPASS；不写入任何文件。
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('check', 'meta', 'convert', 'report', 'all')]
    [string]$Stage = 'all',

    [string]$ConfigFile = '',

    [int]$Limit = 0,
    [int]$Partitions = 0,
    [switch]$NoResume
)

$ErrorActionPreference = 'Stop'
$script:ToolDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$script:Lines = New-Object 'System.Collections.Generic.List[string]'
$script:Fail = 0
$script:Warn = 0

# ================= 输出 =================
function Say {
    param([string]$m, [string]$c = 'Gray')
    Write-Host $m -ForegroundColor $c
    [void]$script:Lines.Add($m)
}
function Step { param([string]$m) Say ('== ' + $m) 'Cyan' }
function Ok { param([string]$m) Say ('   [OK] ' + $m) 'Green' }
function Note { param([string]$m) Say ('   [注意] ' + $m) 'Yellow'; $script:Warn++ }
function Bad { param([string]$m) Say ('   [失败] ' + $m) 'Red'; $script:Fail++ }

function Ensure-Dir {
    param([string]$p)
    if ($p -and -not (Test-Path -LiteralPath $p)) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
}

# ================= 配置 / 口令 / mysql =================
# 单一配置来源：migrate.config.ini（与三个 Access 模块共用同一份）。
# 显式按 UTF-8 读取（不用 Get-Content -Encoding，避免 PS 5.1 的编码歧义）。
function Read-IniFile {
    param([string]$Path)
    $cfg = @{}
    $txt = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    foreach ($raw in ($txt -split "`r?`n")) {
        $line = $raw.Trim()
        if ($line -eq '') { continue }
        if ($line.StartsWith(';') -or $line.StartsWith('#') -or $line.StartsWith('[')) { continue }
        $p = $line.IndexOf('=')
        if ($p -lt 1) { continue }
        $k = $line.Substring(0, $p).Trim()
        $v = $line.Substring($p + 1).Trim()
        if ($k -ne '') { $cfg[$k] = $v }
    }
    return $cfg
}

function Get-ToolConfig {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Join-Path $script:ToolDir 'migrate.config.ini' }
    if (-not (Test-Path -LiteralPath $Path)) {
        throw ('找不到配置文件: ' + $Path + '（应放在工具包目录；可在站点后台「管理中心 → 迁移数据体检 → 迁移准备」生成并下载）')
    }
    Say ('配置文件: ' + $Path)
    $cfg = Read-IniFile -Path $Path
    $required = @('SourceMdb', 'ExportedFiles', 'WorkDir', 'OutDir', 'MetaSql', 'MetaReport',
                  'ContentSql', 'DbHost', 'DbPort', 'DbName', 'DbUser', 'TargetTable', 'DocTable',
                  'UserTable', 'DocIdCol', 'BlobCol', 'UserIdCol', 'UserNameCol', 'MysqlExe',
                  'WordRestartEvery', 'Partitions', 'MetaBatchRows')
    $miss = @()
    foreach ($k in $required) { if (-not $cfg.ContainsKey($k)) { $miss += $k } }
    if ($miss.Count -gt 0) { throw ('配置文件缺少键: ' + ($miss -join ', ')) }
    return $cfg
}

function Resolve-MysqlExe {
    param([string]$Name)
    $c = Get-Command $Name -ErrorAction SilentlyContinue
    if ($c -ne $null) {
        if ($c.Path) { return $c.Path }
        return $c.Source
    }
    if (Test-Path -LiteralPath $Name) { return $Name }
    throw ('找不到 mysql 客户端: ' + $Name + ' —— 请把 migrate.config.ini 的 MysqlExe 配成完整路径')
}

function Set-DbPassword {
    if ($env:MYSQL_PWD) { return }
    if ($env:MIGRATE_DBPASS) { $env:MYSQL_PWD = $env:MIGRATE_DBPASS; return }
    throw '未提供数据库口令：请先执行  set MYSQL_PWD=你的口令  （或 setx MIGRATE_DBPASS ...），详见 migrate/README.md'
}

function Invoke-Mysql {
    param([string[]]$QueryArgs, [string]$MysqlExe)
    Set-DbPassword
    $errFile = [System.IO.Path]::GetTempFileName()
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'   # 避免 stderr 的普通警告被 Stop 升级为终止错误
    try {
        $out = & $MysqlExe @QueryArgs 2> $errFile
        [int]$code = $LASTEXITCODE
        [string]$err = ''
        try { $err = ((Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue) -join ' ').Trim() } catch {}
        return [pscustomobject]@{ ExitCode = $code; StdOut = @($out); StdErr = $err }
    } finally {
        $ErrorActionPreference = $prev
        try { Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue } catch {}
    }
}

function Query-Lines {
    param([string]$Sql, [string]$MysqlExe, $Cfg)
    $r = Invoke-Mysql -MysqlExe $MysqlExe -QueryArgs @('-N', '-B', '--default-character-set=utf8mb4',
            ('-h' + $Cfg.DbHost), ('-P' + [string]$Cfg.DbPort), ('-u' + $Cfg.DbUser), $Cfg.DbName, '-e', $Sql)
    if ($r.ExitCode -ne 0) { throw ('mysql 查询失败: ' + $r.StdErr) }
    return @($r.StdOut | ForEach-Object { [string]$_ })
}

function Query-Scalar {
    param([string]$Sql, [string]$MysqlExe, $Cfg, [string]$Default = '')
    try {
        $lines = Query-Lines -Sql $Sql -MysqlExe $MysqlExe -Cfg $Cfg
        if ($lines.Count -eq 0) { return $Default }
        return $lines[0].Trim()
    } catch {
        return $Default
    }
}

# ================= VBA 侧配置指向校验 =================
# 表名/列名/路径已全部移入 INI，三个 .bas 里只剩一个常量 CFG_INI（指向本 INI）。
# 因此校验从 13 项降为 3 项：只需确认它们都指向工具包目录下的 migrate.config.ini。
function Get-VbaConst {
    param([string]$File, [string]$Name)
    $path = Join-Path $script:ToolDir $File
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $txt = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
    $pattern = '(?m)^\s*(?:Private\s+|Public\s+)?Const\s+' + [regex]::Escape($Name) + '\s+As\s+String\s*=\s*"([^"]*)"'
    $m = [regex]::Match($txt, $pattern)
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Test-VbaConfig {
    param($Cfg)
    $want = Join-Path $script:ToolDir 'migrate.config.ini'
    [int]$bad = 0
    foreach ($f in @('DataMigrate.bas', 'ExportOLE.bas', 'ExportDocMeta.bas')) {
        $v = Get-VbaConst -File $f -Name 'CFG_INI'
        if ($null -eq $v) { Note ($f + ' 未找到 CFG_INI（跳过）'); continue }
        if (([string]$v).Trim() -ine $want) {
            Bad ($f + ' 的 CFG_INI=["' + $v + '"] 未指向 ' + $want)
            $bad++
        }
    }
    if ($bad -eq 0) { Ok '三个 .bas 的 CFG_INI 均指向本工具包的 migrate.config.ini' }
}

# ================= 预检 =================
function Invoke-Check {
    param($Cfg, [string]$MysqlExe)
    Step '预检'
    Ok ('PowerShell ' + $PSVersionTable.PSVersion.ToString() + '（' + $PSVersionTable.PSEdition + '）')
    if ($PSVersionTable.PSEdition -eq 'Core') {
        Bad '需使用 Windows PowerShell 5.1（脚本依赖 Word COM 适配器），请通过 migrate.cmd 启动'
    }

    Set-DbPassword
    Ok '数据库口令已从环境变量读入（不落盘、不回显）'

    # 目标表
    $n = Query-Scalar -Sql ('SELECT COUNT(*) FROM ' + $Cfg.TargetTable) -MysqlExe $MysqlExe -Cfg $Cfg
    if ($n -eq '') {
        Bad ('无法读取 ' + $Cfg.DbName + '.' + $Cfg.TargetTable + '：请确认库/表已存在（安装向导会建 doc_old），且口令与主机正确')
    } else {
        Ok ($Cfg.DbName + '.' + $Cfg.TargetTable + ' 可读，现有 ' + $n + ' 行')
        $cols = Query-Lines -Sql ('SHOW COLUMNS FROM ' + $Cfg.TargetTable) -MysqlExe $MysqlExe -Cfg $Cfg
        [bool]$hasContent = $false
        foreach ($ln in $cols) { if ($ln -match '^DocContent\b') { $hasContent = $true } }
        if ($hasContent) { Ok 'doc_old.DocContent 列存在' } else { Bad 'doc_old 缺 DocContent 列（请先在安装向导/迁移体检页建表）' }
    }

    # 路径
    if (Test-Path -LiteralPath $Cfg.SourceMdb) {
        Ok ('源库副本: ' + $Cfg.SourceMdb + '（请确认这是副本，不是原始档案）')
    } else {
        Note ('未找到 ' + $Cfg.SourceMdb + '（如尚未复制旧库可忽略）')
    }
    if (Test-Path -LiteralPath $Cfg.ExportedFiles) {
        $docN = @(Get-ChildItem -LiteralPath $Cfg.ExportedFiles -File -Filter '*.doc' -ErrorAction SilentlyContinue).Count
        Ok ('导出目录: ' + $Cfg.ExportedFiles + '（.doc ' + $docN + ' 个）')
        if ($docN -eq 0) { Note '导出目录里没有 .doc：请先在 Access 副本中运行 ExportOLE.bas' }
    } else {
        Note ('导出目录尚不存在: ' + $Cfg.ExportedFiles + '（第 ② 步会创建）')
    }
    foreach ($d in @($Cfg.WorkDir, $Cfg.OutDir)) {
        $root = [System.IO.Path]::GetPathRoot($d)
        if ($root) {
            try {
                $disk = Get-WmiObject Win32_LogicalDisk -Filter ("DeviceID='" + $root.TrimEnd('\') + "'")
                if ($disk) {
                    [double]$freeGB = [math]::Round($disk.FreeSpace / 1GB, 1)
                    if ($freeGB -lt 5) { Note ($d + ' 所在盘剩余 ' + $freeGB + ' GB，偏少（正文转换会产生中间 HTML）') }
                    else { Ok ($d + ' 可写，所在盘剩余 ' + $freeGB + ' GB') }
                }
            } catch { Note ('无法读取磁盘剩余空间: ' + $d) }
        }
    }

    # mysql / Word
    Ok ('mysql 客户端: ' + $MysqlExe)
    $w = $null
    try {
        $w = New-Object -ComObject Word.Application
        $w.Visible = $false
        $w.DisplayAlerts = 0
        Ok ('Word COM 可用（版本 ' + $w.Version + '）')
    } catch {
        Bad ('启动 Word 失败: ' + $_.Exception.Message + '（正文转换依赖本机 Word 2007+）')
    } finally {
        if ($w -ne $null) {
            try { $w.Quit() } catch {}
            try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($w) } catch {}
            $w = $null
        }
    }

    Test-VbaConfig -Cfg $Cfg

    Say ''
    if ($script:Fail -eq 0) { Say ('预检通过（注意项 ' + $script:Warn + ' 个）') 'Green' }
    else { Say ('预检未通过：失败 ' + $script:Fail + ' 项，请先按上面提示处理') 'Red' }
    return ($script:Fail -eq 0)
}

# ================= 第 ④ 步：装载元数据 =================
function Invoke-Meta {
    param($Cfg, [string]$MysqlExe)
    Step '装载元数据（ExportDocMeta.bas 的产物 → doc_old）'
    if (-not (Test-Path -LiteralPath $Cfg.MetaSql)) {
        Bad ('找不到 ' + $Cfg.MetaSql + '：请先在 Access 副本中运行 ExportDocMeta.bas（第 ③ 步）')
        return $false
    }
    $fi = Get-Item -LiteralPath $Cfg.MetaSql
    Say ('   元数据 SQL: ' + $Cfg.MetaSql + '（' + [math]::Round($fi.Length / 1KB, 1) + ' KB，' + $fi.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') + '）')

    if (Test-Path -LiteralPath $Cfg.SourceMdb) {
        $mdb = Get-Item -LiteralPath $Cfg.SourceMdb
        if ($mdb.LastWriteTime -gt $fi.LastWriteTime.AddMinutes(10)) {
            Note '元数据 SQL 明显早于源库副本：若刚改过 Access 数据，请重新运行 ExportDocMeta.bas'
        }
    }

    [string]$expect = ''
    if (Test-Path -LiteralPath $Cfg.MetaReport) {
        $txt = [System.IO.File]::ReadAllText($Cfg.MetaReport, [System.Text.Encoding]::UTF8)
        $m = [regex]::Match($txt, '(?m)^Rows\s*:\s*(\d+)')
        if ($m.Success) { $expect = $m.Groups[1].Value }
        [string]$expectTxt = '(未读到)'
        if ($expect -ne '') { $expectTxt = $expect }
        Say ('   元数据报告声称的导出行数: ' + $expectTxt)
    } else {
        Note ('未找到元数据报告 ' + $Cfg.MetaReport + '（不影响导入，但无法自动对账）')
    }

    $before = Query-Scalar -Sql ('SELECT COUNT(*) FROM ' + $Cfg.TargetTable) -MysqlExe $MysqlExe -Cfg $Cfg
    Ensure-Dir $Cfg.OutDir

    Set-DbPassword
    $errLog = Join-Path $Cfg.OutDir 'meta_import_stderr.log'
    $cmd = '"{0}" --default-character-set=utf8mb4 --max-allowed-packet=256M -h{1} -P{2} -u{3} {4} < "{5}" 2> "{6}"' -f `
        $MysqlExe, $Cfg.DbHost, $Cfg.DbPort, $Cfg.DbUser, $Cfg.DbName, $Cfg.MetaSql, $errLog
    cmd /c $cmd
    if ($LASTEXITCODE -ne 0) {
        [string]$e = ''
        try { $e = ((Get-Content -LiteralPath $errLog -ErrorAction SilentlyContinue) -join ' ').Trim() } catch {}
        Bad ('元数据导入失败（mysql 退出码 ' + $LASTEXITCODE + '）：' + $e)
        return $false
    }
    Ok '元数据导入完成'

    $after = Query-Scalar -Sql ('SELECT COUNT(*) FROM ' + $Cfg.TargetTable) -MysqlExe $MysqlExe -Cfg $Cfg
    Say ('   doc_old 行数：' + $before + ' → ' + $after)
    if ($expect -ne '') {
        if ([int64]$after -ge [int64]$expect) { Ok ('对账：目标表行数 ' + $after + ' ≥ 导出行数 ' + $expect) }
        else { Note ('对账：目标表行数 ' + $after + ' < 导出行数 ' + $expect + '，请检查导入日志') }
    }
    return $true
}

# ================= 第 ⑤ 步：转换正文 =================
function Invoke-Convert {
    param($Cfg, [string]$MysqlExe)
    Step '转换正文（.doc → HTML → SQL → doc_old）'
    $conv = Join-Path $script:ToolDir 'Convert-DocToHtml.ps1'
    if (-not (Test-Path -LiteralPath $conv)) { Bad '缺少 Convert-DocToHtml.ps1（应与本脚本同目录）'; return $false }
    if (-not (Test-Path -LiteralPath $Cfg.ExportedFiles)) {
        Bad ('找不到导出目录 ' + $Cfg.ExportedFiles + '：请先在 Access 副本中运行 ExportOLE.bas（第 ② 步）')
        return $false
    }
    Ensure-Dir $Cfg.OutDir
    Ensure-Dir $Cfg.WorkDir

    # 断点续跑：目标表里已有正文的 ID → 跳过清单
    $skipArgs = @()
    if (-not $NoResume) {
        $skipFile = Join-Path $Cfg.OutDir 'skip_ids.txt'
        $sql = 'SELECT id FROM ' + $Cfg.TargetTable + ' WHERE DocContent IS NOT NULL AND DocContent <> '''''
        try {
            $ids = @(Query-Lines -Sql $sql -MysqlExe $MysqlExe -Cfg $Cfg | Where-Object { $_ -ne '' })
            [System.IO.File]::WriteAllLines($skipFile, [string[]]$ids, (New-Object System.Text.UTF8Encoding($false)))
            Say ('   断点续跑：已完成正文 ' + $ids.Count + ' 条，跳过清单 ' + $skipFile)
            $skipArgs = @('-SkipList', $skipFile)
        } catch {
            Note ('无法生成跳过清单（' + $_.Exception.Message + '），本次将全量重跑')
        }
    } else {
        Say '   已指定 -NoResume：本次全量重跑'
    }

    [int]$n = $Cfg.Partitions
    if ($Partitions -gt 0) { $n = $Partitions }
    if ($n -lt 1) { $n = 1 }
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $psExe)) { $psExe = 'powershell.exe' }

    $common = @('-SourceDir', $Cfg.ExportedFiles, '-WorkDir', $Cfg.WorkDir, '-OutSql', $Cfg.ContentSql,
                '-DbHost', $Cfg.DbHost, '-DbPort', [string]$Cfg.DbPort, '-DbName', $Cfg.DbName, '-DbUser', $Cfg.DbUser,
                '-TableName', $Cfg.TargetTable, '-TargetTable', $Cfg.TargetTable,
                '-RestartEvery', [string]$Cfg.WordRestartEvery,
                '-MergeOnly', '-Import') + $skipArgs
    if ($Limit -gt 0) { $common += @('-Limit', [string]$Limit) }

    if ($n -eq 1) {
        # 单片：直接调用，进度实时可见
        try {
            & $conv @common -Partition 0 -Partitions 1
            Ok '转换完成（单片）'
            return $true
        } catch {
            Bad ('转换失败: ' + $_.Exception.Message)
            return $false
        }
    }

    # 多分片：并行启动，各自写日志
    $procs = @()
    for ($i = 0; $i -lt $n; $i++) {
        $log = Join-Path $Cfg.OutDir ('convert_p' + $i + '.out.txt')
        $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $conv) + $common + @('-Partition', [string]$i, '-Partitions', [string]$n)
        $procs += Start-Process -FilePath $psExe -ArgumentList $argList -NoNewWindow -PassThru -RedirectStandardOutput $log
        Say ('   分片 ' + $i + '/' + $n + ' 已启动（输出 ' + $log + '）')
    }
    foreach ($p in $procs) { $p.WaitForExit() }
    $bad = @($procs | Where-Object { $_.ExitCode -ne 0 })
    if ($bad.Count -gt 0) {
        Bad ('有 ' + $bad.Count + ' 个分片失败，请查看 out 目录中的转换日志')
        return $false
    }
    Ok ('全部 ' + $n + ' 个分片完成')
    return $true
}

# ================= 汇总报告 =================
function Invoke-Report {
    param($Cfg, [string]$MysqlExe)
    Step '汇总报告'
    $rows = Query-Lines -Sql ('SELECT COUNT(*) AS total, SUM(DocContent IS NOT NULL AND DocContent <> '''') AS filled FROM ' + $Cfg.TargetTable) -MysqlExe $MysqlExe -Cfg $Cfg
    if ($rows.Count -gt 0) {
        $f = $rows[0] -split "`t"
        $total = [string]$f[0]
        $filled = ''
        if ($f.Count -gt 1) { $filled = [string]$f[1] }
        Say ('   ' + $Cfg.TargetTable + '：共 ' + $total + ' 行，其中已有正文 ' + $filled + ' 行')
        if ($filled -eq '' -or $filled -eq 'NULL') { Say '   已有正文：0 行' }
    }
    $docN = Query-Scalar -Sql 'SELECT COUNT(*) FROM doc' -MysqlExe $MysqlExe -Cfg $Cfg -Default '(读取失败)'
    Say ('   doc（正式库）：' + $docN + ' 行   ← 网页端「迁移体检 → 旧库迁移」把它从 doc_old 迁入')
    $mapN = Query-Scalar -Sql 'SELECT COUNT(*) FROM doc_old_map' -MysqlExe $MysqlExe -Cfg $Cfg -Default ''
    if ($mapN -eq '') { Say '   doc_old_map（台账）：尚未创建（网页端执行过一次迁移后自动建）' }
    else { Say ('   doc_old_map（台账）：' + $mapN + ' 行') }

    # 转换日志尾部
    $logs = @(Get-ChildItem -LiteralPath $Cfg.WorkDir -Filter 'convert_p*.log' -File -ErrorAction SilentlyContinue)
    foreach ($lg in $logs) {
        $tail = @(Get-Content -LiteralPath $lg.FullName -Tail 3 -ErrorAction SilentlyContinue)
        Say ('   [' + $lg.Name + '] ' + (($tail | ForEach-Object { [string]$_ }) -join ' | '))
    }
    if ($logs.Count -eq 0) { Say '   （尚无转换日志：第 ⑤ 步还没跑过）' }
}

function Save-RunReport {
    param($Cfg)
    Ensure-Dir $Cfg.OutDir
    $f = Join-Path $Cfg.OutDir ('report-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.txt')
    [System.IO.File]::WriteAllLines($f, [string[]]$script:Lines, (New-Object System.Text.UTF8Encoding($false)))
    Say ''
    Say ('本次运行报告：' + $f) 'Cyan'
}

# ================= 主流程 =================
Say ''
Say '====== 旧系统迁移工具包 ======' 'Cyan'
$cfg = Get-ToolConfig -Path $ConfigFile
$mysqlExe = Resolve-MysqlExe -Name $cfg.MysqlExe

try {
    switch ($Stage) {
        'check' { [void](Invoke-Check -Cfg $cfg -MysqlExe $mysqlExe) }
        'meta' { [void](Invoke-Meta -Cfg $cfg -MysqlExe $mysqlExe) }
        'convert' { [void](Invoke-Convert -Cfg $cfg -MysqlExe $mysqlExe) }
        'report' { Invoke-Report -Cfg $cfg -MysqlExe $mysqlExe }
        'all' {
            $okAll = Invoke-Check -Cfg $cfg -MysqlExe $mysqlExe
            if ($okAll) { $okAll = Invoke-Meta -Cfg $cfg -MysqlExe $mysqlExe }
            if ($okAll) { [void](Invoke-Convert -Cfg $cfg -MysqlExe $mysqlExe) }
            try { Invoke-Report -Cfg $cfg -MysqlExe $mysqlExe } catch { Note ('汇总报告失败: ' + $_.Exception.Message) }
        }
    }
} catch {
    Bad ('执行中断: ' + $_.Exception.Message)
} finally {
    Save-RunReport -Cfg $cfg
}

Say ''
if ($script:Fail -gt 0) {
    Say ('结束：失败 ' + $script:Fail + ' 项，注意 ' + $script:Warn + ' 项' ) 'Red'
    exit 1
}
Say ('结束：全部通过（注意 ' + $script:Warn + ' 项）') 'Green'
Say '网页端后续步骤：管理中心 → 迁移数据体检（结构/数据转换 → 旧库迁移 → 无主指定 → 新媒标记）' 'Gray'
exit 0
