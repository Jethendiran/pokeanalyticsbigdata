# Rust backend

This crate contains the Axum HTTP API and the production data-processing and Firestore-upload commands. HTTP handlers are kept separate from batch processing so a request never starts a full dataset job.

## Project layout

```text
src/
  main.rs                 Axum server startup and listener
  lib.rs                  Shared crate modules and repository paths
  api/
    mod.rs                API module entry point
    handlers.rs           Routes, request handlers, shared state, and API errors
  firestore.rs            Shared Firestore client creation and connection check
  pipeline/
    battles.rs            Raw episode parsing and battle summaries
    cards.rs              Card-reference extraction and conflict reports
    analytics.rs          Analytics summary generation
    artwork.rs            TCGdex artwork lookup and local asset downloads
    inspection.rs         Manual inspection and dataset analysis utilities
  bin/
    process_data.rs       Runs all local processing stages in order
    process_battles.rs    Runs only battle processing
    build_card_reference.rs
    generate_analytics.rs
    download_card_artwork.rs
    inspect_battle_details.rs
    inspect_card_metadata.rs
    analyze_battle_details.rs
    upload_cards.rs
    upload_battles.rs
    upload_analytics.rs
    firestore_test.rs     Manual Firestore connection check
    firestore_insert_test.rs
```

`src/main.rs` is the default binary and starts the Axum server. The remaining `src/bin` programs are explicit command-line jobs. The API initializes Firestore lazily on the first database-backed request; `/health` reports `503` if Firestore is unavailable. Batch upload jobs still use the shared connection helper that checks Firestore before uploading.

## Process and upload data

The Kaggle download remains in Python. From the repository root, run:

```powershell
python ingestion\download_data.py
```

The download script copies the dataset into `data/raw`. Run the Rust processing pipeline next:

```powershell
cargo run --manifest-path rust_backend\Cargo.toml --bin process_data
```

`process_data` runs these stages:

1. Recursively reads raw JSON episodes and writes `data/processed/battle_summary.json` and `battle_summary.csv`.
2. Recursively extracts card IDs and names, writing `card_reference.json`, `card_reference.csv`, and `card_name_conflicts.json` in `data/processed`.
3. Reads the battle summary and writes `data/analytics/analytics_summary.json`.

The battle stage classifies outcomes and counts steps/events; it does not modify raw files or perform general-purpose cleaning. Invalid/unreadable individual JSON files are reported and skipped, with failure counts printed in the summary.

Stages can also be run separately:

```powershell
cargo run --manifest-path rust_backend\Cargo.toml --bin process_battles
cargo run --manifest-path rust_backend\Cargo.toml --bin build_card_reference
cargo run --manifest-path rust_backend\Cargo.toml --bin generate_analytics
```

## Artwork and manual inspection

These are explicit utility commands; they are not part of `process_data`. The artwork command needs an existing `data/processed/card_catalog.json` (with `id`, `name`, and `category` fields). It queries TCGdex for exact Pokémon-name matches, downloads high-resolution artwork with a low-resolution fallback, updates the catalog's `artwork` fields, and saves images under `dashboard/assets/cards`.

```powershell
cargo run --manifest-path rust_backend\Cargo.toml --bin download_card_artwork
```

The inspection commands use `data/raw` by default. `inspect_battle_details` prints a structure preview from the first sorted JSON episode. `inspect_card_metadata` extracts names from that episode and writes a safe sample file instead of replacing the production card reference. `analyze_battle_details` scans all raw episodes and writes aggregate counts to `data/analytics/battle_analysis_summary.json`.

```powershell
cargo run --manifest-path rust_backend\Cargo.toml --bin inspect_battle_details
cargo run --manifest-path rust_backend\Cargo.toml --bin inspect_card_metadata
cargo run --manifest-path rust_backend\Cargo.toml --bin analyze_battle_details
```

After processing, upload the generated files to Firestore:

```powershell
cargo run --manifest-path rust_backend\Cargo.toml --bin upload_cards
cargo run --manifest-path rust_backend\Cargo.toml --bin upload_battles
cargo run --manifest-path rust_backend\Cargo.toml --bin upload_analytics
```

The upload programs are still separate operations. `upload_battles` currently uploads at most 4,825 records. The API serves reads; it does not launch processing or uploads.

## Run the API and dashboard

Start the Axum server (default port `8000`):

```powershell
cargo run --manifest-path rust_backend\Cargo.toml
```

Then start Streamlit in another terminal:

```powershell
streamlit run dashboard\app.py
```

Set `PORT` to change the API listener port. Set `POKEANALYTICS_API_URL` for the dashboard if the API is not reachable at `http://127.0.0.1:8000`. Configure Google Application Default Credentials for Firestore access.

## Scope and tests

Production processing, artwork downloading, and the previous manual inspection utilities are implemented in Rust. Kaggle dataset acquisition remains Python because it is an external one-off data-ingestion step; Streamlit remains Python because it is the dashboard. The old empty cleaning and Spark placeholders had no implementation and were removed. The artwork command is kept separate from `process_data` because it consumes the categorized `card_catalog.json`, which the raw-data processing stages do not create.

Run the Rust tests and checks with:

```powershell
cargo test --manifest-path rust_backend\Cargo.toml --all-targets
cargo clippy --manifest-path rust_backend\Cargo.toml --all-targets -- -D warnings
```
