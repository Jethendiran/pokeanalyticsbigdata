"""One class per database, same interface:

    b = make_backend("mongodb")
    b.load(data)          -> {"seconds": .., "rows": ..}
    b.q1(episode_id) .. b.q7(params)   -> normalised answers (see dataset.ground_truth)
    b.last_cost           -> what the last query cost (reads / bytes billed / docs examined)

Configuration (environment variables, never hard-coded):
  GCP_PROJECT     (default pokeanalytics-bigdata)   Firestore + BigQuery project
  BQ_DATASET      (default pokeanalytics_bench), BQ_LOCATION (default europe-west1)
  MONGODB_URI     MongoDB Atlas connection string, MONGODB_DB (default pokeanalytics)
"""
from __future__ import annotations

import os
import time
from collections import defaultdict

from db_benchmark.dataset import MATCHES, PLAYER_MATCHES, top_players

PROJECT = os.environ.get("GCP_PROJECT", "pokeanalytics-bigdata")


def _records(df):
    return df.to_dict(orient="records")


def _group(rows, keys) -> dict:
    """client-side GROUP BY for databases without one (Firestore)."""
    acc = defaultdict(lambda: [0, 0])
    for r in rows:
        k = "|".join(str(r[k]) for k in keys)
        acc[k][0] += 1
        acc[k][1] += int(r["won"])
    return dict(acc)


# --------------------------------------------------------------------------- #
class FirestoreBackend:
    """Serverless NoSQL document store. No GROUP BY / JOIN: grouped queries either
    run one aggregation query per known category or scan documents client-side."""
    name = "firestore"
    label = "Firestore"

    def __init__(self, client=None):
        if client is None:
            from google.cloud import firestore
            client = firestore.Client(project=PROJECT)
        self.db = client
        self.last_cost = {}

    def is_loaded(self, data) -> bool:
        meta = self.db.collection("bench_meta").document("dataset").get()
        return meta.exists and meta.to_dict().get("player_matches") == len(data.player_matches)

    def load(self, data) -> dict:
        t = time.perf_counter()
        n = 0
        for name, df, key in ((MATCHES, data.matches, "episode_id"), (PLAYER_MATCHES, data.player_matches, None)):
            col = self.db.collection(name)
            batch = self.db.batch()
            for i, r in enumerate(_records(df)):
                doc_id = str(r[key]) if key else f"{r['episode_id']}_{r['seat']}"
                batch.set(col.document(doc_id), r)
                if (i + 1) % 400 == 0:  # 500 writes max per batch
                    batch.commit(); batch = self.db.batch()
                n += 1
            batch.commit()
        self.db.collection("bench_meta").document("dataset").set(
            {"matches": len(data.matches), "player_matches": len(data.player_matches),
             "deck_types": data.params["deck_types"]})
        return {"seconds": round(time.perf_counter() - t, 2), "rows": n, "method": "batch.set ×400"}

    def _agg(self, q):
        res = q.count(alias="n").sum("won", alias="w").get()
        vals = {a.alias: a.value for a in res[0]}
        n = int(vals["n"])
        self.last_cost = {"reads": max(1, -(-n // 1000))}  # 1 read per 1000 index entries
        return [n, int(vals["w"] or 0)]

    def _filter(self, field, op, value):
        from google.cloud.firestore_v1.base_query import FieldFilter
        return FieldFilter(field, op, value)

    def q1(self, eid):
        d = self.db.collection(MATCHES).document(str(eid)).get().to_dict()
        self.last_cost = {"reads": 1}
        return [int(d["winner"]), int(d["n_turns"])]

    def q2(self, p):
        col = self.db.collection(PLAYER_MATCHES)
        out, reads = {}, 0
        for t in p["deck_types"]:
            out[t] = self._agg(col.where(filter=self._filter("deck_type", "==", t)))
            reads += self.last_cost["reads"]
        self.last_cost = {"reads": reads, "note": f"{len(p['deck_types'])} requêtes d'agrégation (1 par type)"}
        return {k: v for k, v in out.items() if v[0]}

    def _scan(self, fields):
        rows = [d.to_dict() for d in self.db.collection(PLAYER_MATCHES).select(fields).stream()]
        self.last_cost = {"reads": len(rows), "note": "scan client (pas de GROUP BY)"}
        return rows

    def q3(self, p):
        return _group(self._scan(["archetype", "opp_archetype", "won"]), ["archetype", "opp_archetype"])

    def q4(self, p):
        q = (self.db.collection(PLAYER_MATCHES)
             .where(filter=self._filter("deck_cards", "array_contains", p["card"]))
             .where(filter=self._filter("opp_deck_type", "==", p["opp_type"])))
        return self._agg(q)

    def q5(self, p):
        q = self.db.collection(PLAYER_MATCHES).where(filter=self._filter("n_turns", "<=", p["quick_turns"]))
        return self._agg(q)

    def q6(self, p):
        g = _group(self._scan(["player", "won"]), ["player"])
        return top_players([(k, n, w) for k, (n, w) in g.items()], p["top_min_games"])

    def q7(self, p):
        res = self.db.collection(MATCHES).avg("n_turns", alias="a").get()
        self.last_cost = {"reads": 5}  # 4 815 entries / 1000
        return round(float(res[0][0].value), 6)

    def storage(self) -> dict:
        return {"note": "taille non exposée par l'API (voir console Firestore)"}


# --------------------------------------------------------------------------- #
class MongoBackend:
    """NoSQL document store with an aggregation pipeline ($match/$group/$sort)."""
    name = "mongodb"
    label = "MongoDB Atlas"

    def __init__(self, client=None):
        if client is None:
            import pymongo
            uri = os.environ.get("MONGODB_URI")
            if not uri:
                raise RuntimeError("MONGODB_URI non défini (voir .env)")
            client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=15000, appname="pokeanalytics-bench")
        self.db = client[os.environ.get("MONGODB_DB", "pokeanalytics")]
        self.last_cost = {}

    def is_loaded(self, data) -> bool:
        return self.db[PLAYER_MATCHES].estimated_document_count() == len(data.player_matches)

    def load(self, data) -> dict:
        t = time.perf_counter()
        self.db[MATCHES].drop(); self.db[PLAYER_MATCHES].drop()
        m = [{"_id": r["episode_id"], **r} for r in _records(data.matches)]
        self.db[MATCHES].insert_many(m, ordered=False)
        self.db[PLAYER_MATCHES].insert_many(_records(data.player_matches), ordered=False)
        t_ins = time.perf_counter() - t
        pm = self.db[PLAYER_MATCHES]
        for keys in (["deck_type"], ["archetype", "opp_archetype"], ["deck_cards", "opp_deck_type"], ["n_turns"], ["player"]):
            pm.create_index([(k, 1) for k in keys])
        return {"seconds": round(time.perf_counter() - t, 2), "insert_s": round(t_ins, 2),
                "rows": len(m) + len(data.player_matches), "method": "insert_many + 5 index"}

    def _agg(self, pipeline, coll=PLAYER_MATCHES):
        rows = list(self.db[coll].aggregate(pipeline))
        self.last_cost = {"note": "cluster M0 partagé (gratuit)"}
        return rows

    def q1(self, eid):
        d = self.db[MATCHES].find_one({"_id": eid}, {"winner": 1, "n_turns": 1})
        self.last_cost = {}
        return [int(d["winner"]), int(d["n_turns"])]

    def _gw(self, keys, match=None):
        pipe = ([{"$match": match}] if match else []) + [
            {"$group": {"_id": {k: f"${k}" for k in keys}, "n": {"$sum": 1}, "w": {"$sum": "$won"}}}]
        return {"|".join(str(r["_id"][k]) for k in keys): [int(r["n"]), int(r["w"])] for r in self._agg(pipe)}

    def q2(self, p):
        return self._gw(["deck_type"])

    def q3(self, p):
        return self._gw(["archetype", "opp_archetype"])

    def _total(self, match):
        r = self._agg([{"$match": match}, {"$group": {"_id": None, "n": {"$sum": 1}, "w": {"$sum": "$won"}}}])
        return [int(r[0]["n"]), int(r[0]["w"])] if r else [0, 0]

    def q4(self, p):
        return self._total({"deck_cards": p["card"], "opp_deck_type": p["opp_type"]})

    def q5(self, p):
        return self._total({"n_turns": {"$lte": p["quick_turns"]}})

    def q6(self, p):
        rows = self._agg([
            {"$group": {"_id": "$player", "n": {"$sum": 1}, "w": {"$sum": "$won"}}},
            {"$match": {"n": {"$gte": p["top_min_games"]}}},
            {"$addFields": {"r": {"$divide": ["$w", "$n"]}}},
            {"$sort": {"r": -1, "n": -1, "_id": 1}}, {"$limit": 10}])
        return [[r["_id"], int(r["n"]), int(r["w"])] for r in rows]

    def q7(self, p):
        r = self._agg([{"$group": {"_id": None, "a": {"$avg": "$n_turns"}}}], MATCHES)
        return round(float(r[0]["a"]), 6)

    def storage(self) -> dict:
        s = self.db.command("dbstats")
        return {"data_mb": round(s.get("dataSize", 0) / 1e6, 2), "storage_mb": round(s.get("storageSize", 0) / 1e6, 2),
                "index_mb": round(s.get("indexSize", 0) / 1e6, 2)}


# --------------------------------------------------------------------------- #
class BigQueryBackend:
    """Serverless columnar data warehouse (SQL). Built for scans/aggregations,
    every query is a job (fixed overhead), billed per bytes scanned (min 10 MB)."""
    name = "bigquery"
    label = "BigQuery"

    def __init__(self, client=None):
        from google.cloud import bigquery
        self.bq = bigquery
        self.location = os.environ.get("BQ_LOCATION", "europe-west1")
        self.client = client or bigquery.Client(project=PROJECT, location=self.location)
        self.ds = f"{self.client.project}.{os.environ.get('BQ_DATASET', 'pokeanalytics_bench')}"
        self.last_cost = {}

    def _t(self, name):
        return f"`{self.ds}.{name}`"

    def is_loaded(self, data) -> bool:
        try:
            return self.client.get_table(f"{self.ds}.{PLAYER_MATCHES}").num_rows == len(data.player_matches)
        except Exception:  # noqa: BLE001 - NotFound
            return False

    def load(self, data) -> dict:
        bq = self.bq
        ds = bq.Dataset(self.ds); ds.location = self.location
        self.client.create_dataset(ds, exists_ok=True)
        t = time.perf_counter()
        for name, df, cluster in ((MATCHES, data.matches, ["episode_id"]), (PLAYER_MATCHES, data.player_matches, ["deck_type", "archetype"])):
            cfg = bq.LoadJobConfig(write_disposition="WRITE_TRUNCATE", clustering_fields=cluster)
            self.client.load_table_from_dataframe(df, f"{self.ds}.{name}", job_config=cfg).result()
        return {"seconds": round(time.perf_counter() - t, 2), "rows": len(data.matches) + len(data.player_matches),
                "method": "load job (Parquet), tables clusterisées"}

    def _q(self, sql, **params):
        bq = self.bq
        types = {int: "INT64", str: "STRING", float: "FLOAT64"}
        cfg = bq.QueryJobConfig(use_query_cache=False, query_parameters=[
            bq.ScalarQueryParameter(k, types[type(v)], v) for k, v in params.items()])
        job = self.client.query(sql, job_config=cfg)
        rows = list(job.result())
        self.last_cost = {"bytes_billed": job.total_bytes_billed or 0,
                          "bytes_processed": job.total_bytes_processed or 0,
                          "slot_ms": job.slot_millis or 0}
        return rows

    def q1(self, eid):
        r = self._q(f"SELECT winner, n_turns FROM {self._t(MATCHES)} WHERE episode_id = @id", id=int(eid))[0]
        return [int(r.winner), int(r.n_turns)]

    def _gw(self, keys, where="", **params):
        k = ", ".join(keys)
        rows = self._q(f"SELECT {k}, COUNT(*) n, SUM(won) w FROM {self._t(PLAYER_MATCHES)} {where} GROUP BY {k}", **params)
        return {"|".join(str(r[x]) for x in keys): [int(r.n), int(r.w)] for r in rows}

    def q2(self, p):
        return self._gw(["deck_type"])

    def q3(self, p):
        return self._gw(["archetype", "opp_archetype"])

    def _total(self, where, **params):
        r = self._q(f"SELECT COUNT(*) n, IFNULL(SUM(won), 0) w FROM {self._t(PLAYER_MATCHES)} WHERE {where}", **params)[0]
        return [int(r.n), int(r.w)]

    def q4(self, p):
        return self._total("@card IN UNNEST(deck_cards) AND opp_deck_type = @t", card=p["card"], t=p["opp_type"])

    def q5(self, p):
        return self._total("n_turns <= @k", k=p["quick_turns"])

    def q6(self, p):
        rows = self._q(f"""SELECT player, COUNT(*) n, SUM(won) w FROM {self._t(PLAYER_MATCHES)}
                           GROUP BY player HAVING n >= @m
                           ORDER BY SAFE_DIVIDE(w, n) DESC, n DESC, player LIMIT 10""", m=p["top_min_games"])
        return [[r.player, int(r.n), int(r.w)] for r in rows]

    def q7(self, p):
        return round(float(self._q(f"SELECT AVG(n_turns) a FROM {self._t(MATCHES)}")[0].a), 6)

    def storage(self) -> dict:
        b = sum(self.client.get_table(f"{self.ds}.{t}").num_bytes for t in (MATCHES, PLAYER_MATCHES))
        return {"data_mb": round(b / 1e6, 2)}


BACKENDS = {"firestore": FirestoreBackend, "mongodb": MongoBackend, "bigquery": BigQueryBackend}


def make_backend(name: str):
    return BACKENDS[name]()
