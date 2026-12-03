import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


CSV_FIELDS = [
    "episode_id",
    "agent_0_reward",
    "agent_1_reward",
    "agent_0_status",
    "agent_1_status",
    "battle_outcome",
]


def classify_rewards(rewards: Any) -> tuple[str, int, int]:
    if not isinstance(rewards, list) or len(rewards) != 2:
        return "Incomplete", 0, 0
    if rewards == [1, -1]:
        return "Agent 0 Win", 1, 0
    if rewards == [-1, 1]:
        return "Agent 1 Win", 0, 1
    if rewards == [0, 0]:
        return "Draw", 0, 0
    return "Incomplete", 0, 0


def analyze_files(files: list[Path]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    agent_0_wins = 0
    agent_1_wins = 0
    draws = 0
    incomplete = 0
    failed = 0
    status_counts: Counter[str] = Counter()
    rows = []

    for path in files:
        try:
            with path.open(encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, dict):
                raise ValueError("Episode JSON must contain an object")

            rewards = data.get("rewards")
            outcome, agent_0_result, agent_1_result = classify_rewards(rewards)
            agent_0_wins += agent_0_result
            agent_1_wins += agent_1_result
            draws += outcome == "Draw"
            incomplete += outcome == "Incomplete"

            statuses = data.get("statuses")
            if not isinstance(statuses, list):
                statuses = []
            status_counts.update(str(status) for status in statuses)

            valid_rewards = isinstance(rewards, list) and len(rewards) == 2
            rows.append({
                "episode_id": data.get("id", path.stem),
                "agent_0_reward": rewards[0] if valid_rewards else "",
                "agent_1_reward": rewards[1] if valid_rewards else "",
                "agent_0_status": statuses[0] if statuses else "",
                "agent_1_status": statuses[1] if len(statuses) > 1 else "",
                "battle_outcome": outcome,
            })
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            failed += 1

    decisive_battles = agent_0_wins + agent_1_wins
    agent_0_win_rate = (
        agent_0_wins / decisive_battles * 100 if decisive_battles else 0
    )
    agent_1_win_rate = (
        agent_1_wins / decisive_battles * 100 if decisive_battles else 0
    )
    summary = {
        "total_episodes": len(files),
        "processed_episodes": len(rows),
        "decisive_battles": decisive_battles,
        "agent_0_wins": agent_0_wins,
        "agent_1_wins": agent_1_wins,
        "agent_0_win_rate_percent": round(agent_0_win_rate, 2),
        "agent_1_win_rate_percent": round(agent_1_win_rate, 2),
        "agent_wins_in_decisive_battles": agent_0_wins,
        "agent_losses_in_decisive_battles": agent_1_wins,
        "decisive_win_rate_percent": round(agent_0_win_rate, 2),
        "decisive_loss_rate_percent": round(agent_1_win_rate, 2),
        "draw_battles": draws,
        "incomplete_episodes": incomplete,
        "failed_files": failed,
        "agent_status_counts": dict(status_counts),
    }
    return summary, rows


def write_outputs(
    output_dir: Path,
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "win_rate_summary.json").open("w", encoding="utf-8") as file:
        json.dump(summary, file, indent=4)

    with (output_dir / "episode_outcomes.csv").open(
        "w", newline="", encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    raw_dir = root / "data" / "raw"
    output_dir = root / "data" / "analytics"
    files = sorted(raw_dir.glob("*.json"))

    summary, rows = analyze_files(files)
    write_outputs(output_dir, summary, rows)

    print("\n" + "=" * 60)
    print("POKEANALYTICS - WIN/LOSS ANALYSIS")
    print("=" * 60)
    print("Total episodes:", summary["total_episodes"])
    print("Decisive battles:", summary["decisive_battles"])
    print("Agent 0 wins:", summary["agent_0_wins"])
    print("Agent 1 wins:", summary["agent_1_wins"])
    print("Agent 0 win rate:", f"{summary['agent_0_win_rate_percent']:.2f}%")
    print("Agent 1 win rate:", f"{summary['agent_1_win_rate_percent']:.2f}%")
    print("Draw battles:", summary["draw_battles"])
    print("Incomplete episodes:", summary["incomplete_episodes"])
    print("Failed files:", summary["failed_files"])
    print("Results saved in:", output_dir)


if __name__ == "__main__":
    main()
