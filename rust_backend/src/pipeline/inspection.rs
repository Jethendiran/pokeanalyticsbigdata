use super::PipelineResult;
use super::cards::CardReference;
use serde::Serialize;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use walkdir::WalkDir;

#[derive(Debug, Serialize)]
pub struct BattleAnalysis {
    pub total_files: usize,
    pub processed_files: usize,
    pub failed_files: usize,
    pub unique_card_ids: usize,
    pub top_card_ids: Vec<TopCardId>,
    pub event_types: BTreeMap<String, usize>,
    pub turn_information: TurnInformation,
    pub action_length_frequency: BTreeMap<String, usize>,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct TopCardId {
    pub card_id: String,
    pub count: usize,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct TurnInformation {
    pub minimum: Option<i64>,
    pub maximum: Option<i64>,
    pub average: Option<f64>,
}

#[derive(Debug, Default)]
struct BattleCounts {
    card_ids: BTreeMap<String, usize>,
    event_types: BTreeMap<String, usize>,
    action_lengths: BTreeMap<String, usize>,
    turns: Vec<i64>,
}

pub fn inspect_battle_details(raw_dir: &Path) -> PipelineResult<()> {
    let file = first_json_file(raw_dir)?;
    let contents = fs::read_to_string(&file)?;
    let data: Value = serde_json::from_str(&contents)?;
    let steps = data
        .get("steps")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or_default();

    println!("{}", "=".repeat(60));
    println!("POKEANALYTICS - BATTLE DATA STRUCTURE INSPECTION");
    println!("{}", "=".repeat(60));
    println!("File: {}", file.display());

    for step_index in [0, 1, 2, 10, steps.len().saturating_sub(1)] {
        let Some(step) = steps.get(step_index).and_then(Value::as_array) else {
            continue;
        };
        println!("\nSTEP {}", step_index + 1);
        for (agent_index, agent) in step.iter().enumerate() {
            println!("\nAgent {agent_index}");
            println!("Action: {}", preview(&agent["action"], 500));
            println!("Reward: {}", preview(&agent["reward"], 200));
            println!("Status: {}", preview(&agent["status"], 200));

            if let Some(observation) = agent.get("observation").and_then(Value::as_object) {
                let keys: Vec<&str> = observation.keys().map(String::as_str).collect();
                println!("Observation keys: {keys:?}");
                for (key, value) in observation {
                    println!("  {key}: {}", value_type(value));
                    if value.is_object() || value.is_array() {
                        println!("   Preview: {}", preview(value, 700));
                    } else {
                        println!("   Value: {}", preview(value, 200));
                    }
                }
            }

            if let Some(visualize) = agent
                .get("visualize")
                .and_then(Value::as_array)
                .and_then(|values| values.first())
            {
                println!("\nVisualize first record:");
                println!("{}", pretty_preview(visualize, 1500));
            }
        }
    }

    println!("\n{}", "=".repeat(60));
    println!("INSPECTION COMPLETED");
    println!("{}", "=".repeat(60));
    Ok(())
}

pub fn inspect_card_metadata(
    raw_dir: &Path,
    output_path: &Path,
) -> PipelineResult<Vec<CardReference>> {
    let file = first_json_file(raw_dir)?;
    let contents = fs::read_to_string(&file)?;
    let data: Value = serde_json::from_str(&contents)?;
    let mut card_names = BTreeMap::new();

    if let Some(steps) = data.get("steps").and_then(Value::as_array) {
        for agent in steps.iter().filter_map(Value::as_array).flatten() {
            if let Some(visualize) = agent.get("visualize") {
                collect_card_names(visualize, &mut card_names);
            }
            if let Some(current) = agent
                .get("observation")
                .and_then(|observation| observation.get("current"))
            {
                collect_card_names(current, &mut card_names);
            }
        }
    }

    let references: Vec<CardReference> = card_names
        .into_iter()
        .map(|(id, name)| CardReference { id, name })
        .collect();

    println!("{}", "=".repeat(60));
    println!("POKEANALYTICS - CARD NAME EXTRACTION");
    println!("{}", "=".repeat(60));
    println!("Unique card IDs with names found: {}", references.len());
    println!("\nCARD ID -> CARD NAME");
    println!("{}", "-".repeat(60));
    for card in &references {
        println!("{}: {}", card.id, card.name);
    }

    if let Some(parent) = output_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(output_path, serde_json::to_string_pretty(&references)?)?;
    println!(
        "\nSaved sample card reference to: {}",
        output_path.display()
    );
    println!("EXTRACTION COMPLETED");
    Ok(references)
}

pub fn analyze_battle_details(
    raw_dir: &Path,
    output_path: &Path,
) -> PipelineResult<BattleAnalysis> {
    let files = json_files(raw_dir)?;
    let mut counts = BattleCounts::default();
    let mut processed_files = 0;
    let mut failed_files = 0;

    println!("{}", "=".repeat(60));
    println!("POKEANALYTICS - FULL BATTLE DATA ANALYSIS");
    println!("{}", "=".repeat(60));
    println!("JSON files found: {}", files.len());

    for (index, file) in files.iter().enumerate() {
        match read_json(file) {
            Ok(data) => {
                processed_files += 1;
                collect_battle_counts(&data, &mut counts);
            }
            Err(error) => {
                failed_files += 1;
                eprintln!("Failed to inspect {}: {error}", file.display());
            }
        }

        if (index + 1) % 100 == 0 || index + 1 == files.len() {
            println!("Processed {}/{} files", index + 1, files.len());
        }
    }

    let mut top_card_ids: Vec<TopCardId> = counts
        .card_ids
        .iter()
        .map(|(card_id, count)| TopCardId {
            card_id: card_id.clone(),
            count: *count,
        })
        .collect();
    top_card_ids.sort_by(|left, right| {
        right
            .count
            .cmp(&left.count)
            .then_with(|| left.card_id.cmp(&right.card_id))
    });
    top_card_ids.truncate(20);

    let turn_information = TurnInformation {
        minimum: counts.turns.iter().min().copied(),
        maximum: counts.turns.iter().max().copied(),
        average: (!counts.turns.is_empty())
            .then(|| counts.turns.iter().sum::<i64>() as f64 / counts.turns.len() as f64),
    };
    let analysis = BattleAnalysis {
        total_files: files.len(),
        processed_files,
        failed_files,
        unique_card_ids: counts.card_ids.len(),
        top_card_ids,
        event_types: counts.event_types,
        turn_information,
        action_length_frequency: counts.action_lengths,
    };

    println!("\nANALYSIS RESULTS");
    println!("Total JSON files: {}", analysis.total_files);
    println!("Successfully processed: {}", analysis.processed_files);
    println!("Failed files: {}", analysis.failed_files);
    println!("Unique card IDs: {}", analysis.unique_card_ids);
    println!("\nTOP 20 CARD IDS");
    for card in &analysis.top_card_ids {
        println!("Card ID {}: {} occurrences", card.card_id, card.count);
    }
    println!("\nEVENT TYPE FREQUENCY");
    for (event, count) in &analysis.event_types {
        println!("{event}: {count}");
    }
    println!("\nTURN INFORMATION");
    match &analysis.turn_information {
        TurnInformation {
            minimum: Some(minimum),
            maximum: Some(maximum),
            average: Some(average),
        } => {
            println!("Minimum turn: {minimum}");
            println!("Maximum turn: {maximum}");
            println!("Average turn: {average:.2}");
        }
        _ => println!("No turn information found."),
    }
    println!("\nACTION LENGTH FREQUENCY");
    for (length, count) in &analysis.action_length_frequency {
        println!("Action length {length}: {count}");
    }

    if let Some(parent) = output_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(output_path, serde_json::to_string_pretty(&analysis)?)?;
    println!("\nSummary saved to: {}", output_path.display());
    Ok(analysis)
}

fn first_json_file(raw_dir: &Path) -> PipelineResult<PathBuf> {
    json_files(raw_dir)?
        .into_iter()
        .next()
        .ok_or_else(|| format!("No JSON files found in {}", raw_dir.display()).into())
}

fn json_files(raw_dir: &Path) -> PipelineResult<Vec<PathBuf>> {
    let mut files = Vec::new();
    for entry in WalkDir::new(raw_dir) {
        let entry = entry?;
        if entry.file_type().is_file()
            && entry
                .path()
                .extension()
                .and_then(|extension| extension.to_str())
                == Some("json")
        {
            files.push(entry.into_path());
        }
    }
    files.sort();
    Ok(files)
}

fn read_json(path: &Path) -> PipelineResult<Value> {
    let contents = fs::read_to_string(path)?;
    Ok(serde_json::from_str(&contents)?)
}

fn collect_card_names(value: &Value, cards: &mut BTreeMap<i64, String>) {
    match value {
        Value::Object(object) => {
            if let (Some(id), Some(name)) = (
                object.get("id").and_then(Value::as_i64),
                object.get("name").and_then(Value::as_str),
            ) {
                cards.insert(id, name.to_owned());
            }
            for child in object.values() {
                collect_card_names(child, cards);
            }
        }
        Value::Array(values) => {
            for child in values {
                collect_card_names(child, cards);
            }
        }
        _ => {}
    }
}

fn collect_battle_counts(data: &Value, counts: &mut BattleCounts) {
    let Some(steps) = data.get("steps").and_then(Value::as_array) else {
        return;
    };
    for agent in steps.iter().filter_map(Value::as_array).flatten() {
        let Some(observation) = agent.get("observation").and_then(Value::as_object) else {
            continue;
        };

        if let Some(current) = observation.get("current").and_then(Value::as_object) {
            if let Some(turn) = current.get("turn").and_then(Value::as_i64) {
                counts.turns.push(turn);
            }
            if let Some(players) = current.get("players").and_then(Value::as_array) {
                for player in players.iter().filter_map(Value::as_object) {
                    for area in ["active", "bench", "hand", "discard"] {
                        if let Some(cards) = player.get(area).and_then(Value::as_array) {
                            for card in cards {
                                if let Some(id) = card.get("id") {
                                    *counts.card_ids.entry(value_key(id)).or_default() += 1;
                                }
                            }
                        }
                    }
                }
            }
        }

        if let Some(logs) = observation.get("logs").and_then(Value::as_array) {
            for event in logs {
                if let Some(event_type) = event.get("type") {
                    *counts.event_types.entry(value_key(event_type)).or_default() += 1;
                }
            }
        }

        if let Some(action) = agent.get("action").and_then(Value::as_array) {
            *counts
                .action_lengths
                .entry(action.len().to_string())
                .or_default() += 1;
        }
    }
}

#[cfg(test)]
fn collect_card_names_for_test(data: &Value) -> Vec<CardReference> {
    let mut cards = BTreeMap::new();
    if let Some(steps) = data.get("steps").and_then(Value::as_array) {
        for agent in steps.iter().filter_map(Value::as_array).flatten() {
            if let Some(visualize) = agent.get("visualize") {
                collect_card_names(visualize, &mut cards);
            }
            if let Some(current) = agent
                .get("observation")
                .and_then(|observation| observation.get("current"))
            {
                collect_card_names(current, &mut cards);
            }
        }
    }
    cards
        .into_iter()
        .map(|(id, name)| CardReference { id, name })
        .collect()
}

fn value_key(value: &Value) -> String {
    match value {
        Value::String(value) => value.clone(),
        _ => value.to_string(),
    }
}

fn preview(value: &Value, limit: usize) -> String {
    let rendered = value.to_string();
    rendered.chars().take(limit).collect()
}

fn pretty_preview(value: &Value, limit: usize) -> String {
    let rendered = serde_json::to_string_pretty(value).unwrap_or_else(|_| value.to_string());
    rendered.chars().take(limit).collect()
}

fn value_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(_) => "number",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn test_directory(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "pokeanalytics-{name}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ))
    }

    #[test]
    fn extracts_card_metadata_without_touching_production_reference() {
        let data = json!({
            "steps": [[
                {
                    "visualize": [{"id": 15, "name": "Pikachu"}],
                    "observation": {
                        "current": {"cards": [{"id": 16, "name": "Raichu"}]}
                    }
                }
            ]]
        });

        assert_eq!(
            collect_card_names_for_test(&data),
            vec![
                CardReference {
                    id: 15,
                    name: "Pikachu".to_owned()
                },
                CardReference {
                    id: 16,
                    name: "Raichu".to_owned()
                }
            ]
        );
    }

    #[test]
    fn aggregates_card_counts_events_turns_and_action_lengths() {
        let data = json!({
            "steps": [[{
                "action": ["play"],
                "observation": {
                    "current": {
                        "turn": 3,
                        "players": [{"active": [{"id": 15}], "hand": [{"id": 15}]}]
                    },
                    "logs": [{"type": "attack"}]
                }
            }]]
        });
        let mut counts = BattleCounts::default();

        collect_battle_counts(&data, &mut counts);

        assert_eq!(counts.card_ids.get("15"), Some(&2));
        assert_eq!(counts.event_types.get("attack"), Some(&1));
        assert_eq!(counts.turns, vec![3]);
        assert_eq!(counts.action_lengths.get("1"), Some(&1));
    }

    #[test]
    fn empty_turn_data_serializes_as_null_statistics() {
        let information = TurnInformation {
            minimum: None,
            maximum: None,
            average: None,
        };
        let serialized = serde_json::to_value(information).unwrap();
        assert_eq!(serialized["minimum"], Value::Null);
        assert_eq!(serialized["maximum"], Value::Null);
        assert_eq!(serialized["average"], Value::Null);
    }

    #[test]
    fn inspection_commands_write_expected_outputs_and_skip_bad_json() {
        let root = test_directory("inspection");
        let raw_dir = root.join("raw");
        let output_dir = root.join("processed");
        fs::create_dir_all(&raw_dir).unwrap();
        fs::write(
            raw_dir.join("episode.json"),
            r#"{"steps":[[{"visualize":[{"id":7,"name":"Squirtle"}],"observation":{"current":{"turn":2,"players":[{"hand":[{"id":7}]}],"logs":[{"type":"draw"}]}},"action":["play"]}]]}"#,
        )
        .unwrap();
        fs::write(raw_dir.join("z-bad.json"), "{not json").unwrap();

        let sample_path = output_dir.join("card_reference_sample.json");
        let cards = inspect_card_metadata(&raw_dir, &sample_path).unwrap();
        let analysis_path = root.join("analytics").join("battle_analysis_summary.json");
        let analysis = analyze_battle_details(&raw_dir, &analysis_path).unwrap();
        let saved_cards: Vec<CardReference> =
            serde_json::from_slice(&fs::read(&sample_path).unwrap()).unwrap();

        assert_eq!(cards, saved_cards);
        assert_eq!(cards.len(), 1);
        assert_eq!(analysis.total_files, 2);
        assert_eq!(analysis.processed_files, 1);
        assert_eq!(analysis.failed_files, 1);
        assert_eq!(analysis.top_card_ids[0].card_id, "7");
        assert!(analysis_path.exists());
        assert!(!output_dir.join("card_reference.json").exists());

        fs::remove_dir_all(root).unwrap();
    }
}
