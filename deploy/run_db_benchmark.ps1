# Run the database benchmark job in Cloud Run (europe-west1, next to the databases).
#   .\deploy\run_db_benchmark.ps1              # reuse the data already loaded
#   .\deploy\run_db_benchmark.ps1 -Reload      # reload the databases and time the load
param([string]$Region = "europe-west1", [string]$ProjectId = "pokeanalytics-bigdata", [switch]$Reload)
# "Continue": Windows PowerShell 5.1 turns gcloud's informational stderr into
# errors under "Stop". Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = "Continue"
if ($Reload) {
    gcloud run jobs execute pokeanalytics-dbbench --region $Region --project $ProjectId --wait "--args=--load"
} else {
    gcloud run jobs execute pokeanalytics-dbbench --region $Region --project $ProjectId --wait
}
if ($LASTEXITCODE -ne 0) { throw "Job failed - logs: gcloud logging read resource.type=cloud_run_job --limit 50" }
Write-Host "Results published to Firestore (bench_results/latest): dashboard page 'DB Benchmark'." -ForegroundColor Green
