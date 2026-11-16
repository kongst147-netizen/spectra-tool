# -*- coding: utf-8 -*-
<#
.SYNOPSIS
  本地一键检查：ruff + black --check + pyflakes + pytest。
.EXAMPLE
  pwsh -NoProfile -File tools\check.ps1 -Python .\.venv\Scripts\python.exe
#>
param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$Python = (Get-Command $Python -CommandType Application -ErrorAction Stop).Source
$sources = @("spectra", "tests", "examples", "tools/ui_smoke_v3.py")
Push-Location $root
try {
    Write-Host "== ruff ==" -ForegroundColor Cyan
    & $Python -m ruff check @sources
    if ($LASTEXITCODE -ne 0) { throw "ruff 检查未通过" }

    Write-Host "== black --check ==" -ForegroundColor Cyan
    & $Python -m black --check @sources
    if ($LASTEXITCODE -ne 0) { throw "black 检查未通过" }

    Write-Host "== pyflakes ==" -ForegroundColor Cyan
    & $Python -m pyflakes @sources
    if ($LASTEXITCODE -ne 0) { throw "pyflakes 检查未通过" }

    Write-Host "== pytest ==" -ForegroundColor Cyan
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
    $env:PYTHONIOENCODING = "utf-8"
    & $Python -m pytest
    if ($LASTEXITCODE -ne 0) { throw "测试未通过" }

    Write-Host "OK: ruff / black / pyflakes / pytest 全部通过" -ForegroundColor Green
}
finally {
    Pop-Location
}
