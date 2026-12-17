"""Run the whole analytics + ML pipeline in one go.

    python -m analytics.run_all              # analyses + model
    python -m analytics.run_all --no-ml      # analyses only
    python -m analytics.run_all --push       # + write results to Firestore
"""
import argparse

from analytics import deck_analysis, matchup_analysis, win_rate
from analytics.common import load_card_names, load_matches, to_player_long


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ml", action="store_true")
    ap.add_argument("--push", action="store_true", help="push results to Firestore")
    a = ap.parse_args()

    matches = load_matches()
    long = to_player_long(matches, load_card_names())

    print("\n##### WIN-RATE #####");  win_rate.run(matches, long)
    print("\n##### DECKS #####");     deck_analysis.run(matches, long)
    print("\n##### MATCHUPS #####");  matchup_analysis.run(matches, long)
    if not a.no_ml:
        from machine_learning import train_model
        print("\n##### MODÈLE #####"); train_model.run(matches)
    if a.push:
        from database import push_to_firestore
        print("\n##### FIRESTORE #####"); push_to_firestore.main([])


if __name__ == "__main__":
    main()
