# Analytics & Machine Learning

Partie « Data Analytics & ML » de PokéAnalytics. Entrée : la table `matches`
décrite dans [`DATA_CONTRACT.md`](DATA_CONTRACT.md). Sorties : JSON dans
`data/analytics/`, figures dans `reports/figures/`, modèle dans
`machine_learning/models/`, puis poussées dans Firestore.

## Installation

```bash
python -m venv .venv && source .venv/bin/activate   # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

## Lancer

Toutes les commandes se lancent depuis la racine du repo.

```bash
# Pipeline complet (analyses + modèle)
python -m analytics.run_all

# Étape par étape
python -m analytics.win_rate
python -m analytics.deck_analysis
python -m analytics.matchup_analysis
python -m machine_learning.train_model

# Requête ad hoc
python -m analytics.matchup_analysis --card "Dragapult ex" --opp-type Water
python -m analytics.matchup_analysis --max-turns 5
```

Par défaut, le code lit `data/processed/matches.parquet`. Pour pointer ailleurs :
`POKE_MATCHES=chemin/vers/matches.parquet`.

### Tester sans les vraies données

```bash
python tests/make_synthetic_matches.py --n 3000
POKE_MATCHES=data/processed/matches_synthetic.parquet python -m analytics.run_all
```

⚠️ Données **factices** : elles servent uniquement à vérifier que le code tourne.

## Ce que calcule chaque module

| Module | Contenu | Fichiers produits |
|---|---|---|
| `win_rate` | KPIs globaux, avantage du premier joueur, win-rate par joueur / type de deck / archétype, durée des parties, % de parties finies en < 5 tours | `win_rate_summary`, `player_stats`, `deck_type_stats`, `archetype_stats`, `game_length` |
| `deck_analysis` | Taux d'inclusion des cartes, win-rate avec/sans chaque carte, clustering K-Means des decklists (archétypes détectés automatiquement, k choisi par silhouette) | `card_stats`, `deck_clusters` |
| `matchup_analysis` | Matrices type vs type et archétype vs archétype, requêtes « carte X contre type Y » | `matchups_type`, `matchups_archetype` |
| `train_model` | Prédiction du vainqueur avant la partie : baselines, régression logistique, Random Forest et Gradient Boosting, validation croisée 5 folds + hold-out 20 % (accuracy, F1, ROC-AUC, log-loss) | `model_metrics`, `predictions` |

Choix méthodologiques :
- Les taux affichés exigent au moins `POKE_MIN_GAMES` parties (20 par défaut) et sont accompagnés d'un intervalle de confiance de Wilson à 95 %.
- **Type de deck** = énergie typée dominante. **Archétype** = Pokémon « ex » le plus présent dans la liste.
- Le modèle n'utilise que des informations connues **avant** la partie (decklists, premier joueur, niveau des joueurs). Le niveau d'un joueur est calculé sur le train uniquement, en leave-one-out, pour éviter toute fuite de la cible.
- Les données d'entraînement sont dupliquées en inversant les sièges (augmentation), pour que le modèle ne dépende pas de la position 0/1.

## Firestore

```bash
export GOOGLE_APPLICATION_CREDENTIALS=$PWD/secrets/firestore-sa.json   # jamais commité
export FIRESTORE_PROJECT=<id-du-projet-gcp>

python -m database.push_to_firestore --dry-run            # compte les documents, n'écrit rien
python -m database.push_to_firestore                      # résultats d'analyse
python -m database.push_to_firestore --player-matches     # + 2 docs par match (requêtes natives)

# Questions du projet, posées directement à Firestore
python -m database.firestore_queries quick-wins --max-turns 5
python -m database.firestore_queries card-vs-type --card 121 --opp-type Water
```

Collections : `summary`, `player_stats`, `card_stats`, `deck_type_stats`,
`archetype_stats`, `matchups`, `deck_clusters`, `model_metrics`, `predictions`,
`player_matches`.

Quota gratuit : 20 000 écritures par jour. En test, utilise `--limit` avec `--player-matches`.
