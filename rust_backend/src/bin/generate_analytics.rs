use rust_backend::{pipeline::analytics::generate_analytics, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    let summary = generate_analytics(
        &root
            .join("data")
            .join("processed")
            .join("battle_summary.json"),
        &root
            .join("data")
            .join("analytics")
            .join("analytics_summary.json"),
    )?;

    println!("Analytics generated for {} battles.", summary.total_battles);
    Ok(())
}
