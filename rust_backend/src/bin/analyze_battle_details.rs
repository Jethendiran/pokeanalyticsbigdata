use rust_backend::{pipeline::inspection::analyze_battle_details, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    analyze_battle_details(
        &root.join("data").join("raw"),
        &root
            .join("data")
            .join("analytics")
            .join("battle_analysis_summary.json"),
    )?;
    Ok(())
}
