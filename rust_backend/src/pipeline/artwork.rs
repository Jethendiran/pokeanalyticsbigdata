use super::PipelineResult;
use reqwest::Client;
use serde_json::{Value, json};
use std::fs;
use std::path::Path;
use tokio::time::{Duration, sleep};

const TCGDEX_SEARCH_URL: &str = "https://api.tcgdex.net/v2/en/cards";
const REQUEST_DELAY: Duration = Duration::from_millis(200);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, Default)]
pub struct ArtworkReport {
    pub pokemon_cards: usize,
    pub downloaded: usize,
    pub not_found: Vec<String>,
    pub failed: usize,
}

pub async fn download_card_artwork(
    catalog_path: &Path,
    artwork_dir: &Path,
) -> PipelineResult<ArtworkReport> {
    let catalog_contents = fs::read_to_string(catalog_path)?;
    let mut cards: Vec<Value> = serde_json::from_str(&catalog_contents)?;
    fs::create_dir_all(artwork_dir)?;

    let client = Client::builder()
        .user_agent("PokeAnalytics/1.0")
        .timeout(REQUEST_TIMEOUT)
        .no_proxy()
        .build()?;
    let mut report = ArtworkReport {
        pokemon_cards: cards
            .iter()
            .filter(|card| card.get("category").and_then(Value::as_str) == Some("Pokemon"))
            .count(),
        ..ArtworkReport::default()
    };

    println!(
        "Starting artwork download for {} Pokémon cards...",
        report.pokemon_cards
    );

    let mut processed = 0;
    for card in &mut cards {
        if card.get("category").and_then(Value::as_str) != Some("Pokemon") {
            continue;
        }
        processed += 1;

        let name = card
            .get("name")
            .and_then(Value::as_str)
            .ok_or("Pokemon catalog entry is missing a string name")?
            .to_owned();
        let id = card
            .get("id")
            .map(catalog_value_string)
            .filter(|id| !id.is_empty())
            .ok_or("Pokemon catalog entry is missing an id")?;

        println!("[{processed}/{}] Searching: {name}", report.pokemon_cards);
        match fetch_artwork(&client, &name).await {
            Ok(Some(bytes)) => {
                let filename = safe_filename(&id, &name);
                fs::write(artwork_dir.join(&filename), bytes)?;
                let relative_path = Path::new("dashboard")
                    .join("assets")
                    .join("cards")
                    .join(filename);
                card["artwork"] = json!(relative_path.to_string_lossy().replace('\\', "/"));
                report.downloaded += 1;
                println!("  Downloaded successfully.");
            }
            Ok(None) => {
                card["artwork"] = Value::Null;
                report.not_found.push(name.clone());
                println!("  No exact artwork match found.");
            }
            Err(error) => {
                card["artwork"] = Value::Null;
                report.failed += 1;
                report.not_found.push(name.clone());
                eprintln!("  Artwork lookup failed for {name}: {error}");
            }
        }

        if processed < report.pokemon_cards {
            sleep(REQUEST_DELAY).await;
        }
    }

    fs::write(catalog_path, serde_json::to_string_pretty(&cards)?)?;
    println!("\nArtwork download completed!");
    println!("Pokémon cards: {}", report.pokemon_cards);
    println!("Images downloaded: {}", report.downloaded);
    println!("Images not matched or failed: {}", report.not_found.len());
    if report.failed > 0 {
        println!("Lookup failures: {}", report.failed);
    }
    if !report.not_found.is_empty() {
        println!("\nCards without artwork:");
        for name in &report.not_found {
            println!("- {name}");
        }
    }

    Ok(report)
}

async fn fetch_artwork(client: &Client, name: &str) -> Result<Option<Vec<u8>>, reqwest::Error> {
    let results: Vec<Value> = client
        .get(TCGDEX_SEARCH_URL)
        .query(&[("name", name)])
        .send()
        .await?
        .error_for_status()?
        .json()
        .await?;

    let Some(image_base) = results.iter().find_map(|card| {
        let card_name = card.get("name").and_then(Value::as_str)?;
        let image = card.get("image").and_then(Value::as_str)?;
        (!image.is_empty() && normalize_name(card_name) == normalize_name(name)).then_some(image)
    }) else {
        return Ok(None);
    };

    let image_base = image_base.trim_end_matches('/');
    let high_response = client.get(format!("{image_base}/high.png")).send().await?;
    let image_response = if high_response.status().is_success() {
        high_response
    } else {
        client.get(format!("{image_base}/low.png")).send().await?
    };

    Ok(Some(
        image_response.error_for_status()?.bytes().await?.to_vec(),
    ))
}

fn normalize_name(name: &str) -> String {
    name.replace('’', "'")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

fn safe_filename(id: &str, name: &str) -> String {
    let id = safe_slug(id);
    let name = safe_slug(name);
    format!("{id}_{name}.png")
}

fn safe_slug(value: &str) -> String {
    let mut slug = String::new();
    let mut previous_separator = false;
    for character in value.chars() {
        if character.is_ascii_alphanumeric() {
            slug.push(character.to_ascii_lowercase());
            previous_separator = false;
        } else if !previous_separator && !slug.is_empty() {
            slug.push('_');
            previous_separator = true;
        }
    }
    slug.trim_end_matches('_').to_owned()
}

fn catalog_value_string(value: &Value) -> String {
    match value {
        Value::String(value) => value.clone(),
        Value::Number(value) => value.to_string(),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_names_and_creates_safe_filenames() {
        assert_eq!(normalize_name(" Farfetch’d   ex "), "farfetch'd ex");
        assert_eq!(
            safe_filename("../31", "Mr. Mime / Promo"),
            "31_mr_mime_promo.png"
        );
    }
}
