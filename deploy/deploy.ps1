# Deploy PokéAnalytics to Google Cloud Run: 3 services (api, ml, dashboard)
# + 1 job (dbbench: Firestore vs MongoDB Atlas vs BigQuery benchmark).
#
#   gcloud auth login                    # once
#   .\deploy\deploy.ps1                  # from the repo root
#   .\deploy\deploy.ps1 -SkipBuild       # redeploy existing images
#
# Prerequisites: run the analytics pipeline first so that the model exists
#   python -m processing.build_battle_dataset ; python -m analytics.run_all
param(
    [string]$ProjectId = "pokeanalytics-bigdata",
    [string]$Region    = "europe-west1",
    [string]$Repo      = "pokeanalytics",
    [string]$Tag       = (git rev-parse --short HEAD),
    [switch]$SkipBuild
)
# "Continue": Windows PowerShell 5.1 turns gcloud's informational stderr into
# errors under "Stop". Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Gcloud { & gcloud @args; if ($LASTEXITCODE -ne 0) { throw "gcloud $($args -join ' ') failed" } }

foreach ($f in "machine_learning/models/winner_model.joblib", "data/analytics/model_metrics.json", "data/analytics/sample_decks.json", "data/processed/matches.parquet") {
    if (-not (Test-Path $f)) { throw "$f missing: run python -m analytics.run_all first" }
}

Invoke-Gcloud config set project $ProjectId
Write-Host "== Enabling APIs" -ForegroundColor Cyan
Invoke-Gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com firestore.googleapis.com iam.googleapis.com bigquery.googleapis.com secretmanager.googleapis.com

# Dedicated runtime identity with Firestore read/write only (least privilege)
$sa = "pokeanalytics-run@$ProjectId.iam.gserviceaccount.com"
& gcloud iam service-accounts describe $sa *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Gcloud iam service-accounts create pokeanalytics-run --display-name "PokeAnalytics Cloud Run"
}
# Firestore read/write + BigQuery (create/load the benchmark tables, run queries)
foreach ($role in "roles/datastore.user", "roles/bigquery.dataEditor", "roles/bigquery.jobUser") {
    Invoke-Gcloud projects add-iam-policy-binding $ProjectId --member "serviceAccount:$sa" --role $role --condition None --quiet *> $null
}

# MongoDB Atlas connection string: read from .env, stored in Secret Manager (never in an image)
$mongoUri = $null
if (Test-Path .env) {
    $line = Get-Content .env | Where-Object { $_ -match '^\s*MONGODB_URI\s*=' } | Select-Object -First 1
    if ($line) { $mongoUri = ($line -split '=', 2)[1].Trim().Trim('"').Trim("'") }
}
$secretArgs = @()
if ($mongoUri) {
    & gcloud secrets describe mongodb-uri *> $null
    if ($LASTEXITCODE -ne 0) { Invoke-Gcloud secrets create mongodb-uri --replication-policy automatic }
    $tmp = New-TemporaryFile
    [IO.File]::WriteAllText($tmp.FullName, $mongoUri)
    Invoke-Gcloud secrets versions add mongodb-uri --data-file $tmp *> $null
    Remove-Item $tmp
    Invoke-Gcloud secrets add-iam-policy-binding mongodb-uri --member "serviceAccount:$sa" --role roles/secretmanager.secretAccessor --condition None --quiet *> $null
    $secretArgs = @("--set-secrets", "MONGODB_URI=mongodb-uri:latest")
} else {
    Write-Warning "MONGODB_URI absent de .env : MongoDB sera ignoré (benchmark Firestore + BigQuery seulement)"
}

& gcloud artifacts repositories describe $Repo --location $Region *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Gcloud artifacts repositories create $Repo --repository-format docker --location $Region
}

$registry = "$Region-docker.pkg.dev/$ProjectId/$Repo"
if (-not $SkipBuild) {
    Write-Host "== Building images with Cloud Build (tag $Tag)" -ForegroundColor Cyan
    Invoke-Gcloud builds submit --config deploy/cloudbuild.yaml `
        --substitutions "_REGION=$Region,_REPO=$Repo,_TAG=$Tag" .
}

$common = @("--region", $Region, "--platform", "managed", "--allow-unauthenticated",
            "--service-account", $sa, "--max-instances", "5", "--quiet")

Write-Host "== Deploying API (Rust)" -ForegroundColor Cyan
Invoke-Gcloud run deploy pokeanalytics-api --image "$registry/api:$Tag" @common `
    --memory 256Mi --cpu 1 --concurrency 80 --min-instances 0
$apiUrl = (gcloud run services describe pokeanalytics-api --region $Region --format "value(status.url)")

Write-Host "== Deploying ML API (Python)" -ForegroundColor Cyan
Invoke-Gcloud run deploy pokeanalytics-ml --image "$registry/ml:$Tag" @common `
    --memory 1Gi --cpu 1 --concurrency 40 --min-instances 0
$mlUrl = (gcloud run services describe pokeanalytics-ml --region $Region --format "value(status.url)")

Write-Host "== Deploying dashboard (Streamlit)" -ForegroundColor Cyan
Invoke-Gcloud run deploy pokeanalytics-dashboard --image "$registry/dashboard:$Tag" @common `
    --memory 1Gi --cpu 1 --concurrency 40 --min-instances 0 --session-affinity --timeout 3600 `
    --set-env-vars "POKEANALYTICS_API_URL=$apiUrl,POKEANALYTICS_ML_URL=$mlUrl,GCP_PROJECT=$ProjectId,BQ_LOCATION=$Region" @secretArgs
$dashUrl = (gcloud run services describe pokeanalytics-dashboard --region $Region --format "value(status.url)")

Write-Host "== Creating the database benchmark job" -ForegroundColor Cyan
$jobArgs = @("--image", "$registry/dbbench:$Tag", "--region", $Region, "--service-account", $sa,
             "--memory", "1Gi", "--cpu", "1", "--task-timeout", "3600", "--max-retries", "0",
             "--set-env-vars", "GCP_PROJECT=$ProjectId,BQ_LOCATION=$Region,BENCH_REGION=$Region") + $secretArgs
& gcloud run jobs describe pokeanalytics-dbbench --region $Region *> $null
if ($LASTEXITCODE -eq 0) { Invoke-Gcloud run jobs update pokeanalytics-dbbench @jobArgs --quiet }
else { Invoke-Gcloud run jobs create pokeanalytics-dbbench @jobArgs --quiet }

$urls = [ordered]@{ api = $apiUrl; ml = $mlUrl; dashboard = $dashUrl; region = $Region; tag = $Tag }
$urls | ConvertTo-Json | Set-Content -Encoding utf8 deploy/urls.json
Write-Host "`nDeployed:" -ForegroundColor Green
$urls.GetEnumerator() | ForEach-Object { "  {0,-10} {1}" -f $_.Key, $_.Value }
Write-Host "`nBenchmark HTTP :  python -m benchmarks.run_benchmark --deployed"
Write-Host "Benchmark BDD  :  .\deploy\run_db_benchmark.ps1   (résultats visibles dans le dashboard, page DB Benchmark)"
