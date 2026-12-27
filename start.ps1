# Starts the simulated hospital (Docker) and the application on http://127.0.0.1:8100
# -Demo : comptes de demonstration en un clic.  -Patients : ajoute 5 patients fictifs.
param([switch]$Demo, [switch]$Patients, [switch]$NoBrowser)
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (Get-NetTCPConnection -LocalPort 8100 -State Listen -ErrorAction SilentlyContinue) { Write-Host "Deja demarre : http://127.0.0.1:8100"; exit 1 }
docker compose up -d --wait db
if ($LASTEXITCODE -ne 0) { Write-Host 'Demarrez Docker Desktop puis relancez ce script.'; exit 1 }
docker compose up -d fhir
if (-not (Test-Path 'frontend\dist\index.html')) { Push-Location frontend; npm run build; Pop-Location }
Set-Location backend
if ($Demo) { $env:DEMO = '1' }
if ($Patients) { & $py -m app.seed }
if (-not $NoBrowser) { Start-Job { for ($i = 0; $i -lt 60; $i++) { try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8100/api/health | Out-Null; Start-Process http://127.0.0.1:8100; break } catch { Start-Sleep 1 } } } | Out-Null }
Write-Host 'Application : http://127.0.0.1:8100  (Ctrl+C pour arreter)'
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8100
