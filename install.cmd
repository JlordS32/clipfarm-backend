@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\install.ps1" %*
set RESULT=%ERRORLEVEL%
if not defined CI pause
exit /b %RESULT%
