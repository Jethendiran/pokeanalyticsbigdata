use rust_backend::{
    pipeline::{
        analytics::generate_analytics, battles::process_battles, cards::build_card_reference,
    },
    repository_root,
};

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let root = repository_root()?;
    let raw_dir = root.join("data").join("raw");
    let processed_dir = root.join("data").join("processed");

    let cards = build_card_reference(&raw_dir, &processed_dir)?;
    let battles = process_battles(&raw_dir, &processed_dir)?;
    let analytics = generate_analytics(
        &processed_dir.join("battle_summary.json"),
        &root
            .join("data")
            .join("analytics")
            .join("analytics_summary.json"),
    )?;

    println!("Production data processing complete.");
    println!(
        "Cards: {} unique, {} conflicting names; {} card input files failed.",
        cards.unique_cards, cards.name_conflicts, cards.files_failed
    );
    println!(
        "Battles: {} processed from {} files; {} battle input files failed.",
        battles.episodes_processed, battles.files_found, battles.files_failed
    );
    println!(
        "Analytics generated for {} battles.",
        analytics.total_battles
    );
    Ok(())
}
