@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 (
        echo Failed to create the Python environment. Install Python 3.10 or newer.
        exit /b 1
    )
)

set "PYTHON_CMD=.venv\Scripts\python.exe"
echo Installing required libraries and PyInstaller...
"%PYTHON_CMD%" -m pip install -r requirements.txt "pyinstaller>=6.10,<7"
if errorlevel 1 exit /b 1

echo Compiling Windows application...
"%PYTHON_CMD%" compile_windows.py
if errorlevel 1 exit /b 1

echo.
echo Build completed. Create the ZIP archive manually as described in README.md.
exit /b 0
