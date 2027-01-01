@echo off
chcp 65001 >nul
rem Internal helper, called from launch/build scripts in the project directory.
set "PYTHON_CMD=%~dp0.venv\Scripts\python.exe"
if exist "%PYTHON_CMD%" goto check_python
python -c "import sys; assert sys.version_info >= (3,10)" >nul 2>nul
if errorlevel 1 goto use_launcher
python -m venv "%~dp0.venv"
if errorlevel 1 exit /b 1
goto check_python
:use_launcher
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 -m venv "%~dp0.venv"
if errorlevel 1 exit /b 1
goto check_python
:use_python
python -m venv "%~dp0.venv"
if errorlevel 1 (
    echo Install Python 3.10 or newer from python.org and enable the Python launcher or PATH.
    exit /b 1
)
:check_python
"%PYTHON_CMD%" -c "import sys; assert sys.version_info >= (3,10), 'Python 3.10 or newer is required'"
if errorlevel 1 (
    echo Install a supported Python version and recreate the .venv folder.
    exit /b 1
)
"%PYTHON_CMD%" -m ensurepip --upgrade
if errorlevel 1 exit /b 1
"%PYTHON_CMD%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 exit /b 1
"%PYTHON_CMD%" -c "from PyQt5 import QtCore, QtGui, QtWidgets; import dotenv, yadisk, requests"
if errorlevel 1 exit /b 1
if /i not "%~1"=="build" exit /b 0
"%PYTHON_CMD%" -m pip install "pyinstaller>=6.10,<7"
exit /b %errorlevel%
