@echo off
setlocal
chcp 65001 >nul
if "%~1"=="" if exist "%~dp0AprXRD.exe" (
  start "" "%~dp0AprXRD.exe"
  exit /b
)
start "" /min powershell.exe -NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0bin\web_ui\launch.ps1" %*
exit /b %errorlevel%
