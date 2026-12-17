@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call Start-SAID.cmd --features choose
if not errorlevel 1 exit /b 0
pause
exit /b 1
