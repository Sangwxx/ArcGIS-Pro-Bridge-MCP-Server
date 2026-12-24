@echo off
setlocal
cd /d "%~dp0" || exit /b 1
ArcGIS-Pro-Bridge.exe --config > "%TEMP%\ArcGIS-Pro-Bridge-config.json"
if errorlevel 1 (
    pause
    exit /b 1
)
start "" notepad.exe "%TEMP%\ArcGIS-Pro-Bridge-config.json"
