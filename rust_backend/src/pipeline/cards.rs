use super::PipelineResult;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use walkdir::WalkDir;

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardReference {
    pub id: i64,
    pub name: String,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardNameConflict {
    pub id: i64,
    pub existing_name: String,
    pub new_name: String,
}

#[derive(Debug, Default)]
pub struct CardReferenceReport {
    pub files_found: usize,
    pub files_failed: usize,
    pub unique_cards: usize,
    pub name_conflicts: usize,
}

pub fn build_card_reference(
    raw_dir: &Path,
    output_dir: &Path,
) -> PipelineResult<CardReferenceReport> {
    fs::create_dir_all(output_dir)?;
    let mut files: Vec<PathBuf> = Vec::new();
    for entry in WalkDir::new(raw_dir) {
        let path = entry?.into_path();
        if path.is_file() && path.extension().and_then(|ext| ext.to_str()) == Some("json") {
            files.push(path);
        }
    }
    files.sort();

    let mut report = CardReferenceReport {
        files_found: files.len(),
        ..CardReferenceReport::default()
    };
    let mut cards = BTreeMap::new();
    let mut conflicts = Vec::new();

    for path in files {
        match fs::read_to_string(&path)
            .map_err(PipelineError::from)
            .and_then(|content| {
                serde_json::from_str::<Value>(&content).map_err(PipelineError::from)
            }) {
            Ok(data) => collect_battle_cards(&data, &mut cards, &mut conflicts),
            Err(error) => {
                report.files_failed += 1;
                eprintln!("Failed to read {}: {error}", path.display());
            }
        }
    }

    let card_references: Vec<CardReference> = cards
        .into_iter()
        .map(|(id, name)| CardReference { id, name })
        .collect();
    report.unique_cards = card_references.len();
    report.name_conflicts = conflicts.len();

    fs::write(
        output_dir.join("card_reference.json"),
        serde_json::to_string_pretty(&card_references)?,
    )?;

    let mut csv = String::from("\u{feff}id,name\n");
    for card in &card_references {
        csv.push_str(&format!("{},{}\n", card.id, csv_escape(&card.name)));
    }
    fs::write(output_dir.join("card_reference.csv"), csv)?;
    fs::write(
        output_dir.join("card_name_conflicts.json"),
        serde_json::to_string_pretty(&conflicts)?,
    )?;

    Ok(report)
}

type PipelineError = Box<dyn std::error::Error + Send + Sync>;

fn collect_battle_cards(
    data: &Value,
    cards: &mut BTreeMap<i64, String>,
    conflicts: &mut Vec<CardNameConflict>,
) {
    let Some(steps) = data.get("steps").and_then(Value::as_array) else {
        return;
    };

    for agent in steps
        .iter()
        .filter_map(Value::as_array)
        .flat_map(|agents| agents.iter())
    {
        if let Some(visualize) = agent.get("visualize") {
            collect_cards(visualize, cards, conflicts);
        }
        if let Some(current) = agent
            .get("observation")
            .and_then(|observation| observation.get("current"))
        {
            collect_cards(current, cards, conflicts);
        }
    }
}

fn collect_cards(
    value: &Value,
    cards: &mut BTreeMap<i64, String>,
    conflicts: &mut Vec<CardNameConflict>,
) {
    match value {
        Value::Object(object) => {
            if let (Some(id), Some(name)) = (
                object.get("id").and_then(Value::as_i64),
                object.get("name").and_then(Value::as_str),
            ) && !name.trim().is_empty()
            {
                if let Some(existing_name) = cards.get(&id) {
                    if existing_name != name {
                        conflicts.push(CardNameConflict {
                            id,
                            existing_name: existing_name.clone(),
                            new_name: name.to_owned(),
                        });
                    }
                } else {
                    cards.insert(id, name.to_owned());
                }
            }

            for child in object.values() {
                collect_cards(child, cards, conflicts);
            }
        }
        Value::Array(values) => {
            for child in values {
                collect_cards(child, cards, conflicts);
            }
        }
        _ => {}
    }
}

fn csv_escape(value: &str) -> String {
    format!("\"{}\"", value.replace('"', "\"\""))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn finds_cards_recursively_and_records_conflicting_names() {
        let data = json!({
            "steps": [[
                {
                    "visualize": {
                        "cards": [{"id": 25, "name": "Pikachu"}]
                    },
                    "observation": {
                        "current": {"id": 25, "name": "Pikachu Promo"}
                    }
                }
            ]]
        });
        let mut cards = BTreeMap::new();
        let mut conflicts = Vec::new();

        collect_battle_cards(&data, &mut cards, &mut conflicts);

        assert_eq!(cards.get(&25).map(String::as_str), Some("Pikachu"));
        assert_eq!(conflicts.len(), 1);
        assert_eq!(conflicts[0].existing_name, "Pikachu");
        assert_eq!(conflicts[0].new_name, "Pikachu Promo");
    }

    #[test]
    fn ignores_invalid_card_objects() {
        let mut cards = BTreeMap::new();
        let mut conflicts = Vec::new();

        collect_cards(
            &json!({"id": "25", "name": "Pikachu"}),
            &mut cards,
            &mut conflicts,
        );
        collect_cards(&json!({"id": 26, "name": "  "}), &mut cards, &mut conflicts);

        assert!(cards.is_empty());
        assert!(conflicts.is_empty());
    }

    #[test]
    fn builds_reference_from_nested_raw_json() {
        let root = std::env::temp_dir().join(format!(
            "pokeanalytics-cards-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let raw_dir = root.join("raw");
        let output_dir = root.join("processed");
        let nested_dir = raw_dir.join("nested");
        fs::create_dir_all(&nested_dir).unwrap();
        fs::write(
            nested_dir.join("episode.json"),
            r#"{"steps":[[{"visualize":{"card":{"id":7,"name":"Squirtle"}}}]]}"#,
        )
        .unwrap();

        let report = build_card_reference(&raw_dir, &output_dir).unwrap();
        let references: Vec<CardReference> =
            serde_json::from_slice(&fs::read(output_dir.join("card_reference.json")).unwrap())
                .unwrap();

        assert_eq!(report.files_found, 1);
        assert_eq!(
            references,
            vec![CardReference {
                id: 7,
                name: "Squirtle".to_owned(),
            }]
        );
        assert!(
            fs::read_to_string(output_dir.join("card_reference.csv"))
                .unwrap()
                .contains("7,\"Squirtle\"")
        );

        fs::remove_dir_all(root).unwrap();
    }
}
