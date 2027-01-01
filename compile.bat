@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "BUILD_LOG=%~dp0compile_windows.log"
echo Preparing Python and compiling Windows application. Please wait...
echo Build log: "%BUILD_LOG%"
call "%~dp0setup_python.bat" build >"%BUILD_LOG%" 2>&1
if errorlevel 1 goto failed
"%PYTHON_CMD%" "%~dp0compile_windows.py" >>"%BUILD_LOG%" 2>&1
if errorlevel 1 goto failed
type "%BUILD_LOG%"
echo.
echo Build completed. The application path is printed above.
echo Keep the complete _internal folder beside the EXE.
if /i not "%~1"=="--no-pause" pause
exit /b 0
:failed
type "%BUILD_LOG%"
echo.
echo Build failed. See "%BUILD_LOG%" for details.
if /i not "%~1"=="--no-pause" pause
exit /b 1
