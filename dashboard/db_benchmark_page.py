"""Streamlit page: Firestore vs MongoDB Atlas vs BigQuery.

Shows the last benchmark run (Firestore document bench_results/latest, written by
`python -m db_benchmark.run`, fallback db_benchmark/results/latest.json) and lets
you race one query live on the three databases.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
LOCAL_RESULTS = ROOT / "db_benchmark" / "results" / "latest.json"
PROJECT = os.environ.get("GCP_PROJECT", "pokeanalytics-bigdata")

# one fixed colour per database, never re-assigned (validated palette of analytics/common.py)
COLORS = {"firestore": "#2a78d6", "mongodb": "#eb6834", "bigquery": "#1baf7a"}
ORDER = ["firestore", "mongodb", "bigquery"]


@st.cache_data(ttl=60, show_spinner=False)
def load_results() -> tuple[dict | None, str]:
    try:
        from google.cloud import firestore
        doc = firestore.Client(project=PROJECT).collection("bench_results").document("latest").get()
        if doc.exists:
            return json.loads(doc.to_dict()["json"]), "Firestore · bench_results/latest"
    except Exception:  # noqa: BLE001 - no credentials locally, fall back to the file
        pass
    if LOCAL_RESULTS.exists():
        return json.loads(LOCAL_RESULTS.read_text(encoding="utf-8")), str(LOCAL_RESULTS.relative_to(ROOT))
    return None, ""


def fmt_ms(v) -> str:
    if v is None:
        return "—"
    return f"{v / 1000:.2f} s" if v >= 1000 else f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms"


def fmt_cost(c: dict) -> str:
    if not c:
        return "—"
    if "reads" in c:
        return f"{c['reads']:,} lecture{'s' if c['reads'] > 1 else ''}".replace(",", " ")
    if "bytes_billed" in c:
        return f"{c['bytes_billed'] / 1e6:.0f} Mo facturés"
    return c.get("note", "—")


def layout(fig, height=360, ytitle=""):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=30, b=10), plot_bgcolor="rgba(0,0,0,0)",
                      paper_bgcolor="rgba(0,0,0,0)", legend=dict(orientation="h", y=1.12, x=0),
                      yaxis_title=ytitle, bargap=0.25, bargroupgap=0.08)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.2)")
    return fig


def render():
    st.title("🗄️ Benchmark des bases de données cloud")
    st.caption("Mêmes données, mêmes requêtes métier : Firestore (NoSQL serverless) · "
               "MongoDB Atlas (NoSQL, cluster) · BigQuery (entrepôt analytique en colonnes)")

    res, source = load_results()
    if not res:
        st.info("Aucun résultat : lance `python -m db_benchmark.run` (ou le Cloud Run Job).")
        return
    meta = res["meta"]
    bks = [b for b in ORDER if b in res["backends"]]
    ok_bks = [b for b in bks if "error" not in res["backends"][b]]
    queries = meta["queries"]

    st.caption(f"Run du {meta['date'][:16].replace('T', ' ')} UTC · {meta['runner']} · région {meta['region']} · "
               f"{meta['rows']['matches']:,} matchs + {meta['rows']['player_matches']:,} lignes joueur-match · "
               f"{meta['reps']} répétitions par requête · source : {source}".replace(",", " "))
    for b in bks:
        if "error" in res["backends"][b]:
            st.warning(f"{res['backends'][b]['label']} : {res['backends'][b]['error']}")

    # ---- headline tiles ---------------------------------------------------
    cols = st.columns(len(ok_bks) or 1)
    for col, b in zip(cols, ok_bks):
        r = res["backends"][b]
        q = r["queries"]
        good = sum(v["correct"] for v in q.values())
        with col.container(border=True):
            st.markdown(f"<h4 style='color:{COLORS[b]};margin:0'>● {r['label']}</h4>", unsafe_allow_html=True)
            load = r["load"]
            st.metric("Chargement", "déjà chargé" if load.get("skipped") else f"{load['seconds']} s")
            c1, c2 = st.columns(2)
            c1.metric("Lecture par id (Q1)", fmt_ms(q["Q1"]["p50_ms"]))
            c2.metric("Agrégation (Q3)", fmt_ms(q["Q3"]["p50_ms"]))
            st.caption(f"{good}/{len(q)} réponses exactes · connexion {fmt_ms(r['connect_ms'])}")

    # ---- latency per query ------------------------------------------------
    st.subheader("Latence médiane par requête")
    st.caption("Échelle logarithmique : les écarts vont de quelques ms à plusieurs secondes.")
    fig = go.Figure()
    for b in ok_bks:
        q = res["backends"][b]["queries"]
        fig.add_bar(name=res["backends"][b]["label"], marker_color=COLORS[b],
                    x=[f"{k} · {queries[k]['label']}" for k in queries], y=[q[k]["p50_ms"] for k in queries],
                    customdata=[[q[k]["p95_ms"], fmt_cost(q[k].get("cost", {}))] for k in queries],
                    hovertemplate="%{x}<br>p50 %{y:.1f} ms · p95 %{customdata[0]:.1f} ms<br>%{customdata[1]}<extra>"
                                  + res["backends"][b]["label"] + "</extra>")
    fig.update_yaxes(type="log", tickvals=[1, 10, 100, 1000, 10000],
                     ticktext=["1 ms", "10 ms", "100 ms", "1 s", "10 s"])
    st.plotly_chart(layout(fig, 420, "latence médiane"), use_container_width=True)

    # ---- detail table -----------------------------------------------------
    rows = []
    for k, q in queries.items():
        row = {"Requête": f"{k} · {q['label']}", "Ce que ça teste": q["stress"]}
        for b in ok_bks:
            v = res["backends"][b]["queries"][k]
            lab = res["backends"][b]["label"]
            row[f"{lab} p50"] = fmt_ms(v["p50_ms"])
            row[f"{lab} p95"] = fmt_ms(v["p95_ms"])
            row[f"{lab} coût"] = fmt_cost(v.get("cost", {}))
            row[f"{lab} ✓"] = "✅" if v["correct"] else "❌"
        rows.append(row)
    with st.expander("Tableau détaillé (p50, p95, coût, exactitude)", expanded=False):
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    # ---- load + throughput ------------------------------------------------
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Chargement des données")
        loads = [(b, res["backends"][b]["load"]) for b in ok_bks if not res["backends"][b]["load"].get("skipped")]
        if loads:
            fig = go.Figure(go.Bar(x=[res["backends"][b]["label"] for b, _ in loads], y=[l["seconds"] for _, l in loads],
                                   marker_color=[COLORS[b] for b, _ in loads], text=[f"{l['seconds']} s" for _, l in loads],
                                   textposition="outside", hovertext=[l.get("method", "") for _, l in loads]))
            st.plotly_chart(layout(fig, 320, "secondes"), use_container_width=True)
        else:
            st.caption("Données déjà présentes lors de ce run (chargement non re-mesuré).")
    with c2:
        st.subheader("Débit sous charge")
        qsel = st.radio("Requête", ["Q1", "Q4"], horizontal=True, format_func=lambda k: f"{k} · {queries[k]['label']}")
        fig = go.Figure()
        for b in ok_bks:
            conc = res["backends"][b].get("concurrency", {}).get(qsel, [])
            fig.add_scatter(x=[c["concurrency"] for c in conc], y=[c["qps"] for c in conc], mode="lines+markers",
                            name=res["backends"][b]["label"], line=dict(color=COLORS[b], width=2), marker=dict(size=9))
        levels = sorted({c["concurrency"] for b in ok_bks for c in res["backends"][b].get("concurrency", {}).get(qsel, [])})
        fig.update_xaxes(type="log", title="requêtes simultanées", tickvals=levels, ticktext=[str(v) for v in levels])
        st.plotly_chart(layout(fig, 320, "requêtes / s"), use_container_width=True)

    # ---- verdict -----------------------------------------------------------
    st.subheader("Quel outil pour quel usage ?")
    v1, v2, v3 = st.columns(3)
    v1.markdown("**Firestore**  \nLecture/écriture d'un document par id, temps réel, zéro serveur à gérer. "
                "Pas de GROUP BY ni de JOIN : une agrégation par catégorie se fait en plusieurs requêtes ou en "
                "rapatriant les documents (facturés à la lecture). Index composites à déclarer à l'avance.")
    v2.markdown("**MongoDB Atlas**  \nModèle document comme Firestore, mais avec un vrai pipeline d'agrégation "
                "($match, $group, $sort) exécuté côté serveur. Bon compromis transactionnel + analytique, "
                "mais c'est un cluster à dimensionner (le M0 gratuit est partagé).")
    v3.markdown("**BigQuery**  \nSQL complet, chargement massif rapide, scans et agrégations qui passent à l'échelle "
                "du To. Chaque requête est un job (~0,3 s de surcoût fixe mesuré) facturé au volume scanné (10 Mo minimum) : "
                "inadapté à la lecture unitaire derrière une API.")

    # ---- live race ----------------------------------------------------------
    st.divider()
    st.subheader("⚡ Course en direct")
    st.caption("Exécute maintenant la même requête sur les trois bases depuis ce serveur et compare.")
    q = st.selectbox("Requête", list(queries), format_func=lambda k: f"{k} · {queries[k]['label']} ({queries[k]['stress']})")
    if q in ("Q3", "Q6"):
        st.caption("⚠️ Sur Firestore, cette requête lit les ~9 600 documents (facturés à la lecture).")
    if st.button("Lancer la course", type="primary"):
        live_race(q)


@st.cache_resource(show_spinner=False)
def _bench_data():
    from db_benchmark import dataset
    from db_benchmark.run import load_dotenv
    load_dotenv()
    data = dataset.build()
    return data, dataset.ground_truth(data)


@st.cache_resource(show_spinner=False)
def _backend(name: str):
    """Cached per database; a failed connection raises and is therefore not cached."""
    from db_benchmark.backends import BACKENDS
    return BACKENDS[name]()


def live_race(q: str):
    from db_benchmark import dataset
    with st.spinner("Préparation des données…"):
        data, truth = _bench_data()
    out = []
    cols = st.columns(len(ORDER))
    for col, name in zip(cols, ORDER):
        try:
            b = _backend(name)
        except Exception as e:  # noqa: BLE001
            col.warning(f"{name} indisponible : {repr(e)[:200]}")
            continue
        try:
            t = time.perf_counter()
            ans = b.q1(data.params["lookup_ids"][int(time.time()) % 200]) if q == "Q1" else getattr(b, q.lower())(data.params)
            ms = (time.perf_counter() - t) * 1000
            ok = q == "Q1" or dataset.same(ans, truth[q])
            out.append((name, b.label, ms))
            col.metric(b.label, fmt_ms(ms), help=fmt_cost(b.last_cost))
            col.caption(("✅ réponse exacte" if ok else "❌ réponse différente") + " · " + fmt_cost(b.last_cost))
        except Exception as e:  # noqa: BLE001
            col.error(f"{b.label} : {repr(e)[:200]}")
    if out:
        winner = min(out, key=lambda r: r[2])
        st.success(f"🏆 {winner[1]} gagne cette manche en {fmt_ms(winner[2])}")
