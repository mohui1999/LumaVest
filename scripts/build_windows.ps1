$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
python -m pip install -e ".[desktop,build]"
Push-Location web; npm ci; npm run build; Pop-Location
if (Test-Path build) { Remove-Item build -Recurse -Force }
if (Test-Path dist_pkg) { Remove-Item dist_pkg -Recurse -Force }
python -m PyInstaller --noconfirm --clean packaging\lumavest.spec
New-Item -ItemType Directory -Force dist_pkg | Out-Null
Copy-Item dist\LumaVest\* dist_pkg\ -Recurse -Force
$iscc = Get-Command iscc -ErrorAction SilentlyContinue
if ($null -ne $iscc) { & $iscc.Source packaging\LumaVest.iss }
else { Write-Host "已生成 dist_pkg\LumaVest.exe；安装程序需安装 Inno Setup 后重跑。" }
