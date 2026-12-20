# build.ps1 — 打包 GUI 为单文件 exe（输出 dist/BasaltGameManager.exe）
# 用法: powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = "python"
if (-not (Get-Command $py -ErrorAction SilentlyContinue)) { $py = "py" }

& $py -m pip install -r requirements.txt
& $py -m PyInstaller --noconsole --onefile --noconfirm `
    --name BasaltGameManager `
    --hidden-import pystray `
    --hidden-import PIL._tkinter_finder `
    gui/basalt_game_manager.py

Write-Host ""
Write-Host "DONE -> dist/BasaltGameManager.exe"
