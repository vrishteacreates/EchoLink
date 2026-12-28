# Build the Windows EXE for EchoLink.
# Run from the project folder:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_exe.ps1
# Result: dist\EchoLink\EchoLink.exe (keep the whole dist\EchoLink folder together).

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

python -m pip install pyinstaller
python scripts/make_icon.py
python -m PyInstaller --noconfirm echolink.spec

Write-Host ""
Write-Host "Done. Start the app with: dist\EchoLink\EchoLink.exe"
