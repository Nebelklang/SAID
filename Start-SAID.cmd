@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if defined SAID_PYTHON goto run
where py.exe >nul 2>nul
if errorlevel 1 goto python
py -3.12 -I -B setup_said.py %*
goto end
:python
set "SAID_PYTHON=python.exe"
:run
"%SAID_PYTHON%" -I -B setup_said.py %*
:end
if not errorlevel 1 exit /b 0
echo Setup or start failed. Check Python 3.12, available space and the instructions in docs\install.md.
if "%~1"=="" pause
exit /b 1
