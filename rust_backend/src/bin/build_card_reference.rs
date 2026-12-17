use rust_backend::{pipeline::cards::build_card_reference, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    let report = build_card_reference(
        &root.join("data").join("raw"),
        &root.join("data").join("processed"),
    )?;

    println!(
        "Card reference built: {} unique cards, {} conflicts, {} failed files.",
        report.unique_cards, report.name_conflicts, report.files_failed
    );
    Ok(())
}
