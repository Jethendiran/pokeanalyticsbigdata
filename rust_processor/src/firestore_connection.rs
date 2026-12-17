use firestore::FirestoreDb;

const PROJECT_ID: &str = "pokeanalytics-bigdata";

pub async fn create_firestore_client()
-> Result<FirestoreDb, Box<dyn std::error::Error + Send + Sync>> {
    Ok(FirestoreDb::new(PROJECT_ID).await?)
}

#[allow(dead_code)]
pub async fn connect_firestore() -> Result<FirestoreDb, Box<dyn std::error::Error + Send + Sync>> {
    let db = create_firestore_client().await?;

    println!("Firestore client initialized. Checking database access...");

    db.ping().await?;

    println!("Successfully verified Firestore database access!");

    Ok(db)
}
