# One-time setup of the cloud database for the Vercel deployment.
# Copies the local LeadBeast data into it, so the live site shows the same results as this PC.
# Needs: Docker Desktop running with the local database container (lb-postgres).
#
#   cd "c:\New LeadBeast\leadbeast-lite"
#   .\deploy\setup-cloud.ps1
#
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
docker start lb-postgres | Out-Null
& .\.venv\Scripts\leadbeast.exe cloud-setup @args
