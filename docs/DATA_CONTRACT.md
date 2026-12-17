# Contrat de données — `matches`

Ce fichier définit la table produite par l'ingestion (`processing/build_battle_dataset.py`,
en Python ou en Rust) et consommée par `analytics/` et `machine_learning/`.
**Une ligne = un match (épisode).**

Fichier attendu : `data/processed/matches.parquet`
(fallback accepté : `matches.jsonl`, une ligne JSON par match).

| Colonne | Type | Obligatoire | Source dans le JSON Kaggle |
|---|---|---|---|
| `episode_id` | int | oui | `info.EpisodeId` |
| `player_0` | str | oui | `info.TeamNames[0]` |
| `player_1` | str | oui | `info.TeamNames[1]` |
| `reward_0` | int (-1/0/1) | oui | `rewards[0]` |
| `reward_1` | int (-1/0/1) | oui | `rewards[1]` |
| `deck_0` | list[int] (60 ids) | oui | `steps[1][0].action` (decklist envoyée au step 1) |
| `deck_1` | list[int] (60 ids) | oui | `steps[1][1].action` |
| `n_steps` | int | oui | `len(steps)` |
| `n_turns` | int | recommandé | nb de tours de jeu (à extraire de `visualize[].current` ; si absent → null) |
| `first_player` | int (0/1) | recommandé | `visualize[].current.firstPlayer` une fois ≠ -1 |
| `status_0`, `status_1` | str | non | `statuses[0]`, `statuses[1]` |
| `source_date` | str | non | date du dataset Kaggle (ex. `2026-07-15`) |

Règles :
- `reward_0 = 1` → le joueur 0 a gagné ; `reward_0 = reward_1` → match nul.
- Les épisodes avec un statut `ERROR` / `TIMEOUT` peuvent être gardés : l'analyse les filtre.
- Les IDs de cartes correspondent à `data/processed/card_reference.csv`.

Convention d'IDs utilisée par l'analyse (déduite de `card_reference.csv`) :
- `1–20` : énergies (`1..8` = énergies de base G, R, W, L, P, F, D, M)
- `21–1078` : Pokémon
- `≥ 1079` : Dresseurs (objets, supporters, stades, outils)
