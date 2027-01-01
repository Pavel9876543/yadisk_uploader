@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "START_WAIT="
if /i "%~1"=="--wait" set "START_WAIT=/wait"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" %START_WAIT% "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.pyw" %*
    exit /b
)
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" %START_WAIT% pythonw.exe "%~dp0run.pyw" %*
    exit /b
)
where pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" %START_WAIT% pyw.exe -3 "%~dp0run.pyw" %*
    exit /b
)
rem Fallback for installations whose GUI interpreter is not on PATH.
call "%~dp0setup_python.bat"
if errorlevel 1 goto failed
start "" %START_WAIT% "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.pyw" %*
exit /b
:failed
echo.
echo Application could not start. See the error above.
if not defined CI pause
exit /b 1
