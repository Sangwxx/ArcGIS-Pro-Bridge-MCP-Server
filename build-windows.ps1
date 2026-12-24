$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $build = Join-Path $PSScriptRoot 'build'
    $python = Join-Path $build 'venv\Scripts\python.exe'
    uv venv --allow-existing --python 3.12 "$build\venv"
    if ($LASTEXITCODE) { throw '构建环境初始化失败' }
    uv export --locked --no-dev --no-emit-project --output-file "$build\requirements.txt" | Out-Null
    if ($LASTEXITCODE) { throw '依赖导出失败' }
    uv pip install --python $python -r "$build\requirements.txt" pyinstaller==6.22.3
    if ($LASTEXITCODE) { throw '安装构建依赖失败' }
    & $python -m PyInstaller --noconfirm --onedir --name ArcGIS-Pro-Bridge --specpath build --copy-metadata mcp --add-data "$PSScriptRoot\arcgis_runner.py:runner" arcgis_mcp_server.py
    if ($LASTEXITCODE) { throw '打包失败' }
    Copy-Item '生成配置.cmd',LICENSE,SECURITY.md -Destination dist\ArcGIS-Pro-Bridge
    $licenses = 'dist\ArcGIS-Pro-Bridge\_internal\licenses'
    New-Item -ItemType Directory -Force -Path $licenses | Out-Null
    $base = & $python -c "import sys; print(sys.base_prefix)"
    Get-ChildItem $base -Filter 'LICENSE*' -File | Copy-Item -Destination $licenses
    foreach ($package in Get-ChildItem "$build\venv\Lib\site-packages" -Directory -Filter '*.dist-info') {
        $target = Join-Path $licenses $package.BaseName
        Get-ChildItem $package.FullName -Recurse -File -Include 'LICENSE*','COPYING*','NOTICE*' | ForEach-Object {
            New-Item -ItemType Directory -Force -Path $target | Out-Null
            Copy-Item -LiteralPath $_.FullName -Destination $target
        }
    }
    if (Test-Path 'desktop\out\ProBridge.esriAddInX') {
        Copy-Item 'desktop\out\ProBridge.esriAddInX' -Destination dist\ArcGIS-Pro-Bridge
    }
    Compress-Archive -Path dist\ArcGIS-Pro-Bridge -DestinationPath dist\ArcGIS-Pro-Bridge-Windows-x64.zip -Force
} finally {
    Pop-Location
}
