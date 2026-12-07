$ErrorActionPreference = "Stop"

$AppName = "Batch Video-to-Podcast Audio Prep"
$IsccPath = "C:\Program Files\Inno Setup 7\ISCC.exe"

Write-Host "`n=== Step 1: Running unit tests (pytest) ===" -ForegroundColor Cyan
pytest
if ($LASTEXITCODE -ne 0) {
    Write-Error "Tests failed. Aborting build."
}

Write-Host "`n=== Step 2: Cleaning previous build artifacts ===" -ForegroundColor Cyan
if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist\$AppName") { Remove-Item "dist\$AppName" -Recurse -Force }

Write-Host "`n=== Step 3: Building standalone folder with PyInstaller (--onedir) ===" -ForegroundColor Cyan
pyinstaller --noconfirm --onedir --windowed `
    --name "$AppName" `
    --icon "app_icon.ico" `
    --add-binary "ffmpeg.exe;." `
    --add-data "app_icon.ico;." `
    --add-data "User_Guide.pdf;." `
    --collect-all customtkinter `
    --collect-all tkinterdnd2 `
    app.py
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
}

Write-Host "`n=== Step 4: Compiling Windows Installer (Inno Setup 7) ===" -ForegroundColor Cyan
if (-not (Test-Path $IsccPath)) {
    Write-Error "Inno Setup compiler not found at: $IsccPath"
}
& $IsccPath "installer.iss"
if ($LASTEXITCODE -ne 0) {
    Write-Error "Inno Setup compilation failed."
}

Write-Host "`n=== Build Complete! ===" -ForegroundColor Green
Get-ChildItem "dist\*-Setup.exe" | ForEach-Object {
    Write-Host "Installer ready: $($_.FullName) ($([math]::Round($_.Length / 1MB, 1)) MB)" -ForegroundColor Green
}
