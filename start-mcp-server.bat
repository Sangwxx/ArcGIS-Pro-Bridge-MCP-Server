@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1

for %%U in (uv.exe) do set "UV_EXE=%%~$PATH:U"
for %%U in ("%USERPROFILE%\.local\bin\uv.exe" "%LOCALAPPDATA%\Programs\uv\uv.exe" "%USERPROFILE%\.cargo\bin\uv.exe") do (
    if not defined UV_EXE if exist "%%~U" set "UV_EXE=%%~U"
)
if not defined UV_EXE (
    echo [arcgis-mcp] uv.exe not found. https://docs.astral.sh/uv/ 1>&2
    exit /b 1
)
"%UV_EXE%" run --locked --no-dev arcgis_mcp_server.py
exit /b %errorlevel%
