# Deploy PokéAnalytics to Google Cloud Run (3 services: api, ml, dashboard).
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
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Gcloud { & gcloud @args; if ($LASTEXITCODE -ne 0) { throw "gcloud $($args -join ' ') failed" } }

foreach ($f in "machine_learning/models/winner_model.joblib", "data/analytics/model_metrics.json", "data/analytics/sample_decks.json") {
    if (-not (Test-Path $f)) { throw "$f missing: run python -m analytics.run_all first" }
}

Invoke-Gcloud config set project $ProjectId
Write-Host "== Enabling APIs" -ForegroundColor Cyan
Invoke-Gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com firestore.googleapis.com iam.googleapis.com

# Dedicated runtime identity with Firestore read/write only (least privilege)
$sa = "pokeanalytics-run@$ProjectId.iam.gserviceaccount.com"
& gcloud iam service-accounts describe $sa *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Gcloud iam service-accounts create pokeanalytics-run --display-name "PokeAnalytics Cloud Run"
}
Invoke-Gcloud projects add-iam-policy-binding $ProjectId --member "serviceAccount:$sa" --role roles/datastore.user --condition None --quiet *> $null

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
    --set-env-vars "POKEANALYTICS_API_URL=$apiUrl,POKEANALYTICS_ML_URL=$mlUrl"
$dashUrl = (gcloud run services describe pokeanalytics-dashboard --region $Region --format "value(status.url)")

$urls = [ordered]@{ api = $apiUrl; ml = $mlUrl; dashboard = $dashUrl; region = $Region; tag = $Tag }
$urls | ConvertTo-Json | Set-Content -Encoding utf8 deploy/urls.json
Write-Host "`nDeployed:" -ForegroundColor Green
$urls.GetEnumerator() | ForEach-Object { "  {0,-10} {1}" -f $_.Key, $_.Value }
Write-Host "`nBenchmark:  python -m benchmarks.run_benchmark --deployed"
