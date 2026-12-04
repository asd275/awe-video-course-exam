$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = '1'
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    Write-Host '请先按 docs\视频自动组卷.md 安装Python环境和课程组件。'
    exit 1
}
Write-Host '视频自动组卷：http://127.0.0.1:8770/course'
Write-Host '关闭本窗口会停止服务。模型密钥只在本地网页填写。'
& $taskPython -m awe.cli web --port 8770
