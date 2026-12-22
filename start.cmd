@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\start.ps1" %*
set RESULT=%ERRORLEVEL%
if not "%RESULT%"=="0" if not defined CI pause
exit /b %RESULT%
