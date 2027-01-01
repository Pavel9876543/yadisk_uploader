@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0android"
set "BUILD_LOG=%~dp0compile_android.log"
echo Building Android APK. Please wait...
echo Build log: "%BUILD_LOG%"
if exist keystore.properties (
    call gradlew.bat --console=plain :app:publishRelease >"%BUILD_LOG%" 2>&1
) else (
    echo No release key configured; building a debug-signed APK.
    call gradlew.bat --console=plain :app:publishDebug >"%BUILD_LOG%" 2>&1
)
if errorlevel 1 goto failed
type "%BUILD_LOG%"
echo.
echo APK and version file: "%~dp0Сборка Android"
if /i not "%~1"=="--no-pause" pause
exit /b 0
:failed
type "%BUILD_LOG%"
echo.
echo Android build failed. Install JDK 17 and Android SDK 35; see README.md.
echo Details: "%BUILD_LOG%"
if /i not "%~1"=="--no-pause" pause
exit /b 1
