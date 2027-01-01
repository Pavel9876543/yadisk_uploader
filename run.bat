@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
call "%~dp0setup_python.bat"
if errorlevel 1 goto failed
"%PYTHON_CMD%" "%~dp0app\main.py" %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo.
echo Application could not start. See the error above.
if not defined CI pause
exit /b 1
