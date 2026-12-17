use rust_backend::{pipeline::inspection::inspect_card_metadata, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    inspect_card_metadata(
        &root.join("data").join("raw"),
        &root
            .join("data")
            .join("processed")
            .join("card_reference_sample.json"),
    )?;
    Ok(())
}
