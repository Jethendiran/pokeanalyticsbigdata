"""Firestore connection helper.

Auth: set GOOGLE_APPLICATION_CREDENTIALS to the service-account JSON
(never commit it), and optionally FIRESTORE_PROJECT / FIRESTORE_DATABASE.

    export GOOGLE_APPLICATION_CREDENTIALS=$PWD/secrets/firestore-sa.json
    export FIRESTORE_PROJECT=<gcp-project-id>
"""
from __future__ import annotations

import math
import os
import re
from typing import Iterable

BATCH_SIZE = 400  # Firestore limit is 500 writes per batch


def get_client():
    from google.cloud import firestore
    return firestore.Client(
        project=os.environ.get("FIRESTORE_PROJECT"),
        database=os.environ.get("FIRESTORE_DATABASE", "(default)"),
    )


def safe_id(value) -> str:
    """Firestore document ids cannot contain '/' and must not be '.' or '..'."""
    s = re.sub(r"[/\\#?\[\]]", "_", str(value)).strip() or "_"
    return s[:1500]


def clean(v):
    """Recursively replace NaN/inf (not accepted by Firestore) by None."""
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    return v


def write_collection(db, name: str, docs: Iterable[dict], id_field: str | None = None,
                     id_func=None, dry_run: bool = False) -> int:
    """Upsert docs into a collection with batched writes. Returns count."""
    docs = list(docs)
    if dry_run:
        print(f"[dry-run] {name}: {len(docs)} documents")
        return len(docs)
    col = db.collection(name)
    batch, n = db.batch(), 0
    for d in docs:
        if id_func:
            ref = col.document(safe_id(id_func(d)))
        elif id_field:
            ref = col.document(safe_id(d[id_field]))
        else:
            ref = col.document()
        batch.set(ref, clean(d))
        n += 1
        if n % BATCH_SIZE == 0:
            batch.commit()
            batch = db.batch()
    batch.commit()
    print(f"[firestore] {name}: {n} documents écrits")
    return n
