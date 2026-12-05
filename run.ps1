# Windows の開発用起動スクリプト（run.sh と同じ役割）。
#   py -3.13 -m venv .venv; .venv\Scripts\pip install -r requirements.txt
#   .\run.ps1
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe -m app.main
