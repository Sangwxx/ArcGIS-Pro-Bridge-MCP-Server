param([switch]$Install)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $local = Join-Path $env:LOCALAPPDATA 'ArcGIS-Pro-Bridge\dotnet\dotnet.exe'
    $cli = if (Test-Path $local) { $local } else { 'dotnet' }
    $pro = Get-ItemProperty 'HKCU:\SOFTWARE\ESRI\ArcGISPro','HKLM:\SOFTWARE\ESRI\ArcGISPro' -ErrorAction SilentlyContinue |
        Where-Object InstallDir | Select-Object -First 1 -ExpandProperty InstallDir
    $bin = Join-Path $pro 'bin'
    & $cli build ProBridge.csproj -c Release "-p:ArcBin=$bin"
    if ($LASTEXITCODE) { throw '扩展编译失败' }
    & $cli format ProBridge.csproj --verify-no-changes --no-restore
    if ($LASTEXITCODE) { throw '格式检查失败' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $folder = New-Item -ItemType Directory -Force out
    $file = Join-Path $folder.FullName 'ProBridge.esriAddInX'
    $zip = [IO.Compression.ZipFile]::Open($file + '.new', 'Create')
    try {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$PSScriptRoot\Config.daml", 'Config.daml') | Out-Null
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$PSScriptRoot\bin\Release\net6.0-windows\ProBridgeThemes.dll", 'Install/ProBridgeThemes.dll') | Out-Null
    } finally { $zip.Dispose() }
    Move-Item -LiteralPath ($file + '.new') -Destination $file -Force
    if ($Install) {
        $process = Start-Process -FilePath "$bin\RegisterAddIn.exe" -ArgumentList ('"' + $file + '" /s') -WindowStyle Hidden -PassThru -Wait
        if ($process.ExitCode) { throw "扩展注册退出码 $($process.ExitCode)" }
    }
} finally { Pop-Location }
