use super::PipelineResult;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::path::Path;
use walkdir::WalkDir;

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct BattleSummary {
    pub episode_id: String,
    pub agent_0_reward: Value,
    pub agent_1_reward: Value,
    pub agent_0_status: Value,
    pub agent_1_status: Value,
    pub battle_outcome: String,
    pub total_steps: usize,
    pub total_events: usize,
}

#[derive(Debug, Default)]
pub struct BattleProcessingReport {
    pub files_found: usize,
    pub files_failed: usize,
    pub episodes_processed: usize,
    pub agent_0_wins: usize,
    pub agent_1_wins: usize,
    pub draws: usize,
    pub incomplete: usize,
    pub total_steps: usize,
    pub total_events: usize,
}

pub fn process_battles(
    raw_dir: &Path,
    output_dir: &Path,
) -> PipelineResult<BattleProcessingReport> {
    fs::create_dir_all(output_dir)?;

    let mut report = BattleProcessingReport::default();
    let mut records = Vec::new();

    for entry in WalkDir::new(raw_dir) {
        let entry = entry?;
        let path = entry.path();
        if !path.is_file() || path.extension().and_then(|ext| ext.to_str()) != Some("json") {
            continue;
        }

        report.files_found += 1;
        match process_battle_file(path) {
            Ok(record) => {
                match record.battle_outcome.as_str() {
                    "AGENT_0_WIN" => report.agent_0_wins += 1,
                    "AGENT_1_WIN" => report.agent_1_wins += 1,
                    "DRAW" => report.draws += 1,
                    _ => report.incomplete += 1,
                }
                report.total_steps += record.total_steps;
                report.total_events += record.total_events;
                records.push(record);
            }
            Err(error) => {
                report.files_failed += 1;
                eprintln!("Failed to process {}: {error}", path.display());
            }
        }
    }

    report.episodes_processed = records.len();
    write_battle_outputs(output_dir, &records)?;
    Ok(report)
}

fn process_battle_file(path: &Path) -> PipelineResult<BattleSummary> {
    let content = fs::read_to_string(path)?;
    let data: Value = serde_json::from_str(&content)?;
    Ok(summarize_battle(&data))
}

fn summarize_battle(data: &Value) -> BattleSummary {
    let rewards = data["rewards"].as_array().cloned().unwrap_or_default();
    let statuses = data["statuses"].as_array().cloned().unwrap_or_default();
    let steps = data["steps"].as_array().cloned().unwrap_or_default();
    let outcome = classify_battle(&rewards);
    let total_events = steps
        .iter()
        .filter_map(Value::as_array)
        .flat_map(|agents| agents.iter())
        .filter_map(|agent| agent["observation"]["logs"].as_array())
        .map(Vec::len)
        .sum();

    BattleSummary {
        episode_id: data["id"].as_str().unwrap_or("UNKNOWN").to_owned(),
        agent_0_reward: rewards.first().cloned().unwrap_or(Value::Null),
        agent_1_reward: rewards.get(1).cloned().unwrap_or(Value::Null),
        agent_0_status: statuses.first().cloned().unwrap_or(Value::Null),
        agent_1_status: statuses.get(1).cloned().unwrap_or(Value::Null),
        battle_outcome: outcome.to_owned(),
        total_steps: steps.len(),
        total_events,
    }
}

fn classify_battle(rewards: &[Value]) -> &'static str {
    if rewards.len() != 2 {
        return "INCOMPLETE";
    }

    match (rewards[0].as_i64(), rewards[1].as_i64()) {
        (Some(1), Some(-1)) => "AGENT_0_WIN",
        (Some(-1), Some(1)) => "AGENT_1_WIN",
        (Some(0), Some(0)) => "DRAW",
        _ => "INCOMPLETE",
    }
}

fn write_battle_outputs(output_dir: &Path, records: &[BattleSummary]) -> PipelineResult<()> {
    let json_path = output_dir.join("battle_summary.json");
    fs::write(&json_path, serde_json::to_string_pretty(records)?)?;

    let mut csv = String::from(
        "episode_id,agent_0_reward,agent_1_reward,agent_0_status,agent_1_status,battle_outcome,total_steps,total_events\n",
    );
    for record in records {
        let cells = [
            record.episode_id.clone(),
            csv_value(&record.agent_0_reward),
            csv_value(&record.agent_1_reward),
            csv_value(&record.agent_0_status),
            csv_value(&record.agent_1_status),
            record.battle_outcome.clone(),
            record.total_steps.to_string(),
            record.total_events.to_string(),
        ];
        csv.push_str(
            &cells
                .iter()
                .map(|cell| csv_escape(cell))
                .collect::<Vec<_>>()
                .join(","),
        );
        csv.push('\n');
    }

    fs::write(output_dir.join("battle_summary.csv"), csv)?;
    Ok(())
}

fn csv_value(value: &Value) -> String {
    match value {
        Value::Null => String::new(),
        Value::String(value) => value.clone(),
        _ => value.to_string(),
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
    fn classifies_battle_rewards() {
        assert_eq!(classify_battle(&[json!(1), json!(-1)]), "AGENT_0_WIN");
        assert_eq!(classify_battle(&[json!(-1), json!(1)]), "AGENT_1_WIN");
        assert_eq!(classify_battle(&[json!(0), json!(0)]), "DRAW");
        assert_eq!(classify_battle(&[json!(1)]), "INCOMPLETE");
    }

    #[test]
    fn escapes_csv_fields() {
        assert_eq!(
            csv_escape("Pikachu, \"promo\""),
            "\"Pikachu, \"\"promo\"\"\""
        );
    }

    #[test]
    fn counts_nested_battle_events() {
        let data = json!({
            "id": "battle-1",
            "rewards": [1, -1],
            "statuses": ["won", "lost"],
            "steps": [
                [
                    {"observation": {"logs": ["a", "b"]}},
                    {"observation": {"logs": ["c"]}}
                ]
            ]
        });

        let record = summarize_battle(&data);

        assert_eq!(record.episode_id, "battle-1");
        assert_eq!(record.battle_outcome, "AGENT_0_WIN");
        assert_eq!(record.total_steps, 1);
        assert_eq!(record.total_events, 3);
    }

    #[test]
    fn processes_nested_episode_files_and_writes_summaries() {
        let root = std::env::temp_dir().join(format!(
            "pokeanalytics-battles-{}-{}",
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
            r#"{"id":"episode-1","rewards":[-1,1],"statuses":["lost","won"],"steps":[[{"observation":{"logs":["turn"]}}]]}"#,
        )
        .unwrap();

        let report = process_battles(&raw_dir, &output_dir).unwrap();
        let records: Vec<BattleSummary> =
            serde_json::from_slice(&fs::read(output_dir.join("battle_summary.json")).unwrap())
                .unwrap();

        assert_eq!(report.files_found, 1);
        assert_eq!(report.episodes_processed, 1);
        assert_eq!(report.agent_1_wins, 1);
        assert_eq!(records[0].episode_id, "episode-1");
        assert_eq!(records[0].total_events, 1);
        assert!(
            fs::read_to_string(output_dir.join("battle_summary.csv"))
                .unwrap()
                .contains("\"episode-1\"")
        );

        fs::remove_dir_all(root).unwrap();
    }
}
