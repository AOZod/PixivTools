# PixivGallery 一键打包：构建、归档旧版本、输出新版本
$ErrorActionPreference = "Stop"

$AppName = "PixivGallery"
$Workspace = $PSScriptRoot
$RepoRoot = Split-Path $PSScriptRoot -Parent
$OutputRoot = Join-Path $RepoRoot "输出区"
$CurrentDir = Join-Path $OutputRoot $AppName
$OldDir = Join-Path (Join-Path $RepoRoot "完成区\旧版本") $AppName
$ExeName = "$AppName.exe"
$Entry = "gallery_app.py"

New-Item -ItemType Directory -Force -Path $CurrentDir, $OldDir | Out-Null
Set-Location $Workspace

Write-Host "正在打包 $AppName ..."
python -m PyInstaller --noconfirm --clean --onefile --windowed --name $AppName --collect-data pypinyin $Entry
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

$BuiltExe = Join-Path $Workspace "dist\$ExeName"
if (-not (Test-Path $BuiltExe)) { throw "未找到打包结果: $BuiltExe" }

$CurrentExe = Join-Path $CurrentDir $ExeName
if (Test-Path $CurrentExe) {
    $Stamp = (Get-Item $CurrentExe).LastWriteTime.ToString("yyyyMMdd_HHmmss")
    $Archive = Join-Path $OldDir ("{0}_{1}.exe" -f $AppName, $Stamp)
    $Index = 1
    while (Test-Path $Archive) {
        $Archive = Join-Path $OldDir ("{0}_{1}_{2}.exe" -f $AppName, $Stamp, $Index)
        $Index++
    }
    Move-Item -Force $CurrentExe $Archive
    Write-Host "旧版本已归档: $Archive"
}

Copy-Item -Force $BuiltExe $CurrentExe
Remove-Item -Recurse -Force (Join-Path $Workspace "build"), (Join-Path $Workspace "dist"), (Join-Path $Workspace "$AppName.spec") -ErrorAction SilentlyContinue
Write-Host "新版本已输出: $CurrentExe"
