use super::PipelineResult;
use super::battles::BattleSummary;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::Path;

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct AnalyticsSummary {
    pub total_battles: usize,
    pub agent_0_wins: usize,
    pub agent_1_wins: usize,
    pub draws: usize,
    pub incomplete_battles: usize,
    pub decisive_battles: usize,
    pub agent_0_win_rate: f64,
    pub agent_1_win_rate: f64,
    pub total_steps: usize,
    pub total_events: usize,
    pub average_steps_per_battle: f64,
    pub average_events_per_battle: f64,
}

pub fn generate_analytics(
    battle_summary_path: &Path,
    output_path: &Path,
) -> PipelineResult<AnalyticsSummary> {
    let contents = fs::read_to_string(battle_summary_path)?;
    let battles: Vec<BattleSummary> = serde_json::from_str(&contents)?;
    let analytics = calculate_analytics(&battles);

    if let Some(parent) = output_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(output_path, serde_json::to_string_pretty(&analytics)?)?;

    Ok(analytics)
}

fn calculate_analytics(battles: &[BattleSummary]) -> AnalyticsSummary {
    let mut agent_0_wins = 0;
    let mut agent_1_wins = 0;
    let mut draws = 0;
    let mut incomplete_battles = 0;
    let mut total_steps = 0;
    let mut total_events = 0;

    for battle in battles {
        match battle.battle_outcome.as_str() {
            "AGENT_0_WIN" => agent_0_wins += 1,
            "AGENT_1_WIN" => agent_1_wins += 1,
            "DRAW" => draws += 1,
            "INCOMPLETE" => incomplete_battles += 1,
            other => eprintln!(
                "Unknown outcome '{}' for episode {}",
                other, battle.episode_id
            ),
        }

        total_steps += battle.total_steps;
        total_events += battle.total_events;
    }

    let total_battles = battles.len();
    let decisive_battles = agent_0_wins + agent_1_wins;

    AnalyticsSummary {
        total_battles,
        agent_0_wins,
        agent_1_wins,
        draws,
        incomplete_battles,
        decisive_battles,
        agent_0_win_rate: percentage(agent_0_wins, decisive_battles),
        agent_1_win_rate: percentage(agent_1_wins, decisive_battles),
        total_steps,
        total_events,
        average_steps_per_battle: average(total_steps, total_battles),
        average_events_per_battle: average(total_events, total_battles),
    }
}

fn percentage(part: usize, total: usize) -> f64 {
    if total == 0 {
        0.0
    } else {
        part as f64 / total as f64 * 100.0
    }
}

fn average(total: usize, count: usize) -> f64 {
    if count == 0 {
        0.0
    } else {
        total as f64 / count as f64
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn battle(outcome: &str, steps: usize, events: usize) -> BattleSummary {
        BattleSummary {
            episode_id: "episode".to_owned(),
            agent_0_reward: Value::Null,
            agent_1_reward: Value::Null,
            agent_0_status: Value::Null,
            agent_1_status: Value::Null,
            battle_outcome: outcome.to_owned(),
            total_steps: steps,
            total_events: events,
        }
    }

    #[test]
    fn calculates_rates_and_averages() {
        let summary = calculate_analytics(&[
            battle("AGENT_0_WIN", 4, 8),
            battle("AGENT_1_WIN", 2, 4),
            battle("DRAW", 6, 12),
        ]);

        assert_eq!(summary.total_battles, 3);
        assert_eq!(summary.decisive_battles, 2);
        assert_eq!(summary.agent_0_win_rate, 50.0);
        assert_eq!(summary.agent_1_win_rate, 50.0);
        assert_eq!(summary.average_steps_per_battle, 4.0);
        assert_eq!(summary.average_events_per_battle, 8.0);
    }

    #[test]
    fn empty_input_produces_zero_rates_and_averages() {
        let summary = calculate_analytics(&[]);

        assert_eq!(summary.total_battles, 0);
        assert_eq!(summary.agent_0_win_rate, 0.0);
        assert_eq!(summary.agent_1_win_rate, 0.0);
        assert_eq!(summary.average_steps_per_battle, 0.0);
        assert_eq!(summary.average_events_per_battle, 0.0);
    }
}
