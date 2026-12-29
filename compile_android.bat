@echo off
setlocal
cd /d "%~dp0android"
if exist keystore.properties (
    call gradlew.bat :app:publishRelease
) else (
    echo Building debug-signed APK. Keep the same signing key for future updates.
    call gradlew.bat :app:publishDebug
)
if errorlevel 1 exit /b 1
echo APK and version file: %~dp0dist\android
