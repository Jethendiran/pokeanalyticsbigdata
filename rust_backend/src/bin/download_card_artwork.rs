use rust_backend::{pipeline::artwork::download_card_artwork, repository_root};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    let report = download_card_artwork(
        &root
            .join("data")
            .join("processed")
            .join("card_catalog.json"),
        &root.join("dashboard").join("assets").join("cards"),
    )
    .await?;

    println!(
        "Artwork job complete: {} downloaded, {} not found, {} lookup failures.",
        report.downloaded,
        report.not_found.len(),
        report.failed
    );
    Ok(())
}
