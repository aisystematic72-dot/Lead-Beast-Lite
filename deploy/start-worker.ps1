# Start the worker on this PC for the live (Vercel) site.
# It picks up campaign runs queued from the live site's Run button and writes results to the cloud
# database. Leave this window open while runs should happen.
#
#   cd "c:\New LeadBeast\leadbeast-lite"
#   .\deploy\start-worker.ps1
#
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .env.cloud)) { Write-Host "Run .\deploy\setup-cloud.ps1 first."; exit 1 }
Get-Content .env.cloud | Where-Object { $_ -match '^\s*[A-Z_]+=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    Set-Item -Path "Env:$($k.Trim())" -Value $v.Trim()
}
Write-Host "LeadBeast worker for the live site is running. Close this window to stop it."
& .\.venv\Scripts\leadbeast.exe worker
