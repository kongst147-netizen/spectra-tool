#Requires -Version 7.0
<#
.SYNOPSIS
    SpectraTool 一键打包脚本（Windows x64 / PyInstaller onedir）。

.DESCRIPTION
    流程：检查环境/资源 → 调用 PyInstaller 分析 build/spectra.spec
          → 校验 exe 是否生成 → 打印耗时与体积 → 可选打 zip。

    为什么把工作目录放在 build/_work 而不是 PyInstaller 默认的 build/：
    build/ 里放着 spec、入口桩、图标脚本等源文件，PyInstaller 默认会往 build/ 里
    写一堆中间产物；混在一起后 clean 时容易误删源文件，也不利于 .gitignore 精确排除。

.PARAMETER Python
    Python 解释器路径。可用 SPECTRA_BUILD_PY 指定，默认找仓库内 .venv，再找 PATH。

.PARAMETER Zip
    打包成功后额外生成 dist/SpectraTool-<version>-win64.zip，便于直接分发。

.PARAMETER SkipIcon
    跳过图标重建（默认会自动检查 assets/app.ico，缺失时用 Pillow 重新生成）。

.PARAMETER NoIsolation
    受限环境兜底：禁用 PyInstaller 的隔离子进程（它用匿名管道向子进程传句柄，
    部分沙箱/EDR 会拦截句柄继承，报 OSError [Errno 22] Invalid argument 后中断构建）。
    正常机器不要加这个开关。

.EXAMPLE
    pwsh -NoProfile -File build\build.ps1 -Python .\.venv\Scripts\python.exe -Zip
#>

[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$Zip,
    [switch]$SkipIcon,
    [switch]$NoIsolation
)

$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot
$RepoRoot = Split-Path -Parent $ScriptDir
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not $Python) {
    if ($env:SPECTRA_BUILD_PY) {
        $Python = $env:SPECTRA_BUILD_PY
    } elseif (Test-Path -LiteralPath $VenvPython -PathType Leaf) {
        $Python = $VenvPython
    } else {
        $Python = "python"
    }
}
$command = Get-Command $Python -CommandType Application -ErrorAction SilentlyContinue
if (-not $command) { throw "找不到 Python 解释器 $Python。请用 -Python 指定虚拟环境的解释器。" }
$Python = $command.Source

$DistDir = Join-Path $RepoRoot "dist"
$DistApp = Join-Path $DistDir "SpectraTool"
$WorkDir = Join-Path $ScriptDir "_work"
$SpecFile = Join-Path $ScriptDir "spectra.spec"
$IconFile = Join-Path $RepoRoot "assets\app.ico"
$EntryPoint = Join-Path $RepoRoot "spectra\app.py"
$InitPy = Join-Path $RepoRoot "spectra\__init__.py"

# 版本号只从 spectra/__init__.py 读，避免提示文案/zip 名写死后和真实版本对不上
$Version = "0.0.0"
if (Test-Path -LiteralPath $InitPy) {
    $verMatch = Select-String -LiteralPath $InitPy -Pattern '__version__\s*=\s*"([^"]+)"'
    if ($verMatch) { $Version = $verMatch.Matches[0].Groups[1].Value }
}

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Format-Size([double]$Bytes) {
    if ($Bytes -ge 1GB) { return "{0:N1} GB" -f ($Bytes / 1GB) }
    if ($Bytes -ge 1MB) { return "{0:N1} MB" -f ($Bytes / 1MB) }
    return "{0:N0} KB" -f ($Bytes / 1KB)
}

Write-Host "SpectraTool 打包脚本" -ForegroundColor Green
Write-Host "仓库根目录：$RepoRoot"

# ---------------------------------------------------------------- 0) 环境检查
Write-Step "检查 Python、Tcl/Tk 与 PyInstaller"
$pyVersion = & $Python --version 2>&1
Write-Host "  解释器：$pyVersion"
& $Python -c "import struct, sys, tkinter; sys.exit(sys.version_info < (3, 9) or struct.calcsize('P') != 8)"
if ($LASTEXITCODE -ne 0) { throw "构建需要带 Tcl/Tk 的 64 位 Python 3.9 或更高版本。" }
$piVersion = & $Python -m PyInstaller --version 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 不可用。请按 README 安装 .[build]。"
}
Write-Host "  PyInstaller：$piVersion"

# 包结构未就绪时尽早失败，避免浪费时间分析依赖
if (-not (Test-Path -LiteralPath $EntryPoint)) {
    throw "未找到 spectra/app.py，无法打包。"
}
if (-not (Test-Path -LiteralPath $SpecFile)) {
    throw "未找到打包配置：$SpecFile"
}

# 图标是 spec 的硬依赖（EXE 的 icon 参数），缺失时自动生成
if (-not $SkipIcon -and -not (Test-Path -LiteralPath $IconFile)) {
    Write-Step "缺少 assets/app.ico，使用 Pillow 重新生成"
    & $Python (Join-Path $ScriptDir "make_icon.py")
    if ($LASTEXITCODE -ne 0) { throw "图标生成失败（make_icon.py 返回 $LASTEXITCODE）" }
}

# ---------------------------------------------------------------- 1) 打包
Write-Step "调用 PyInstaller（onedir / windowed，可能要 1-3 分钟）"
$originalPath = $env:PYTHONPATH
$originalIsolation = $env:PYI_DISABLE_ISOLATION
$originalCache = $env:PYINSTALLER_CONFIG_DIR
$stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
Push-Location $RepoRoot
try {
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $WorkDir "cache"
    if ($NoIsolation) {
        Write-Host "  已启用 -NoIsolation" -ForegroundColor Yellow
        $env:PYTHONPATH = Join-Path $ScriptDir "_noisolate"
        $env:PYI_DISABLE_ISOLATION = "1"
    }
    & $Python -m PyInstaller --noconfirm --clean --distpath $DistDir --workpath $WorkDir $SpecFile
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
    $env:PYTHONPATH = $originalPath
    $env:PYI_DISABLE_ISOLATION = $originalIsolation
    $env:PYINSTALLER_CONFIG_DIR = $originalCache
    $stopwatch.Stop()
}
$elapsed = $stopwatch.Elapsed

if ($exitCode -ne 0) {
    throw "PyInstaller 打包失败（退出码 $exitCode）。详情见上方构建日志。"
}
$exePath = Join-Path $DistApp "SpectraTool.exe"
if (-not (Test-Path -LiteralPath $exePath)) {
    throw "PyInstaller 返回 0 但没有生成 $exePath，请检查日志。"
}
Copy-Item -LiteralPath (Join-Path $RepoRoot "LICENSE"), (Join-Path $RepoRoot "THIRD_PARTY_NOTICES.md") -Destination $DistApp

# ---------------------------------------------------------------- 3) 结果
Write-Step "打包完成"
$totalBytes = (Get-ChildItem -LiteralPath $DistApp -Recurse -File | Measure-Object -Property Length -Sum).Sum
$exeBytes = (Get-Item -LiteralPath $exePath).Length
Write-Host ("  耗时：{0:mm\:ss}（{1:N1} 秒）" -f $elapsed, $elapsed.TotalSeconds)
Write-Host ("  产物：{0}" -f $DistApp)
Write-Host ("  exe ：{0}（{1}）" -f $exePath, (Format-Size $exeBytes))
Write-Host ("  整个目录：{0}" -f (Format-Size $totalBytes))
Write-Host "  提示：onedir 必须整个目录一起分发，不能只拷 exe。"

# 顺手把关键 warning 摘要打出来：缺模块/缺数据往往在这里首次暴露
$warnFile = Join-Path $WorkDir "spectra\warn-spectra.txt"
if (Test-Path -LiteralPath $warnFile) {
    $missing = Select-String -LiteralPath $warnFile -Pattern "^missing module named" -ErrorAction SilentlyContinue
    if ($missing) {
        Write-Host ""
        Write-Host ("  warning 摘要：{0} 条 missing module（完整列表见 {1}）" -f $missing.Count, $warnFile) -ForegroundColor Yellow
        $missing | Select-Object -First 8 | ForEach-Object { Write-Host ("    " + $_.Line) }
    }
}

# ---------------------------------------------------------------- 3) 压缩包
if ($Zip) {
    Write-Step "生成 zip"
    $zipPath = Join-Path $DistDir "SpectraTool-$Version-win64.zip"
    Compress-Archive -LiteralPath $DistApp -DestinationPath $zipPath -CompressionLevel Optimal -Force
    Write-Host ("  已生成：{0}（{1}）" -f $zipPath, (Format-Size (Get-Item -LiteralPath $zipPath).Length))
}

Write-Host ""
Write-Host "完成。" -ForegroundColor Green
