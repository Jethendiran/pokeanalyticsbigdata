use rust_backend::{pipeline::inspection::inspect_battle_details, repository_root};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    inspect_battle_details(&root.join("data").join("raw"))?;
    Ok(())
}
