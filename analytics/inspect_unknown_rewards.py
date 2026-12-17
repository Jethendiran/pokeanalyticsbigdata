import csv
import json
from pathlib import Path


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    raw_dir = project_root / "data" / "raw"
    outcomes_path = project_root / "data" / "analytics" / "episode_outcomes.csv"

    with outcomes_path.open(encoding="utf-8") as file:
        rows = csv.DictReader(file)
        incomplete_ids = {
            row["episode_id"]
            for row in rows
            if row["battle_outcome"] == "Incomplete"
        }

    print("INCOMPLETE EPISODE REWARDS")
    print("=" * 60)
    found = set()

    for path in raw_dir.glob("*.json"):
        try:
            with path.open(encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, dict):
                continue

            episode_id = data.get("id", path.stem)
            if episode_id in incomplete_ids:
                print("Episode:", episode_id)
                print("Rewards:", data.get("rewards"))
                print("Statuses:", data.get("statuses"))
                print("-" * 60)
                found.add(episode_id)
        except (json.JSONDecodeError, OSError):
            continue

    print("Incomplete episodes found:", len(found))


if __name__ == "__main__":
    main()
