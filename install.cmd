@echo off
if not exist "%~dp0scripts\windows\install.ps1" (
    echo Extract the whole ClipFarm zip first, then run install.cmd from the extracted folder.
    if not defined CI pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\install.ps1" %*
set RESULT=%ERRORLEVEL%
if not defined CI pause
exit /b %RESULT%
