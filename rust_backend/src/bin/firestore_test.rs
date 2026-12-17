use rust_backend::firestore;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    println!("Connecting to PokéAnalytics Firestore...");

    let _db = firestore::connect_firestore().await?;

    println!("Firestore connection test completed successfully!");

    Ok(())
}
