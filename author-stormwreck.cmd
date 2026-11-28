@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0scripts\stormwreck-author.ps1" %*
set "authorCode=%ERRORLEVEL%"
echo.
pause
exit /b %authorCode%
