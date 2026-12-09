# logsop Windows 构建入口（跨平台逻辑在 build/build.py）
# 用法: powershell -ExecutionPolicy Bypass -File build\build.ps1
param(
    [string]$PythonVersion = "3.12"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

python (Join-Path $PSScriptRoot "build.py") --python $PythonVersion
exit $LASTEXITCODE
