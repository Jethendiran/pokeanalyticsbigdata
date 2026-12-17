import csv
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "analytics" / "episode_outcomes.py"
SPEC = importlib.util.spec_from_file_location("episode_outcomes", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
win_rate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(win_rate)


class WinRateTests(unittest.TestCase):
    def test_agent_win_outcomes_are_counted_separately(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            episodes = [
                {"id": "a", "rewards": [1, -1]},
                {"id": "b", "rewards": [-1, 1]},
                {"id": "c", "rewards": [0, 0]},
                {"id": "d", "rewards": [1]},
            ]
            paths = []
            for index, episode in enumerate(episodes):
                path = root / f"{index}.json"
                path.write_text(json.dumps(episode), encoding="utf-8")
                paths.append(path)

            summary, rows = win_rate.analyze_files(paths)

        self.assertEqual(summary["agent_0_wins"], 1)
        self.assertEqual(summary["agent_1_wins"], 1)
        self.assertEqual(summary["decisive_battles"], 2)
        self.assertEqual(summary["agent_0_win_rate_percent"], 50.0)
        self.assertEqual(summary["draw_battles"], 1)
        self.assertEqual(summary["incomplete_episodes"], 1)
        self.assertEqual(
            [row["battle_outcome"] for row in rows],
            ["Agent 0 Win", "Agent 1 Win", "Draw", "Incomplete"],
        )

    def test_empty_input_produces_zero_rates_and_no_rows(self) -> None:
        summary, rows = win_rate.analyze_files([])

        self.assertEqual(summary["agent_0_win_rate_percent"], 0)
        self.assertEqual(summary["agent_1_win_rate_percent"], 0)
        self.assertEqual(summary["decisive_battles"], 0)
        self.assertEqual(rows, [])

        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            win_rate.write_outputs(output_dir, summary, rows)
            with (output_dir / "episode_outcomes.csv").open(
                encoding="utf-8", newline=""
            ) as file:
                self.assertEqual(next(csv.reader(file)), win_rate.CSV_FIELDS)


if __name__ == "__main__":
    unittest.main()
