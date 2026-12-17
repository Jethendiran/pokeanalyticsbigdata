# Run the database benchmark job in Cloud Run (europe-west1, next to the databases).
#   .\deploy\run_db_benchmark.ps1              # reuse the data already loaded
#   .\deploy\run_db_benchmark.ps1 -Reload      # reload the databases and time the load
param([string]$Region = "europe-west1", [switch]$Reload)
$ErrorActionPreference = "Stop"
$extra = if ($Reload) { @("--args=--load") } else { @() }
gcloud run jobs execute pokeanalytics-dbbench --region $Region --wait @extra
if ($LASTEXITCODE -ne 0) { throw "Job en échec : gcloud logging read 'resource.type=cloud_run_job' --limit 50" }
Write-Host "Résultats publiés dans Firestore (bench_results/latest) : page « DB Benchmark » du dashboard." -ForegroundColor Green
