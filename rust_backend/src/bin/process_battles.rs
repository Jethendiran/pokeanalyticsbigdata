use rust_backend::{pipeline::battles::process_battles, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    let report = process_battles(
        &root.join("data").join("raw"),
        &root.join("data").join("processed"),
    )?;

    println!(
        "Battle processing complete: {} episodes from {} files; {} files failed.",
        report.episodes_processed, report.files_found, report.files_failed
    );
    Ok(())
}
