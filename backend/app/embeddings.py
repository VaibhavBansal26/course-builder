"""Local passage embeddings (fastembed, BAAI/bge-small-en-v1.5, 384-d) stored in pgvector.

Runs on the CPU with no API key. The model (~130 MB) is downloaded once on first use.
Set EMBEDDINGS=0 to turn embeddings off; related passages then use full-text search.
"""
from __future__ import annotations

import logging
import os
import threading

from sqlalchemy import select

from .db import EMBED_DIM, Passage, SessionLocal

MODEL_NAME = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
ENABLED = os.environ.get("EMBEDDINGS", "1") != "0"
log = logging.getLogger("embeddings")
_model = None
_lock = threading.Lock()


def _get_model():
    global _model
    with _lock:
        if _model is None:
            from fastembed import TextEmbedding
            _model = TextEmbedding(MODEL_NAME)
        return _model


def embed(texts: list[str]) -> list[list[float]]:
    vecs = [list(map(float, v)) for v in _get_model().embed(texts, batch_size=32)]
    if vecs and len(vecs[0]) != EMBED_DIM:
        raise ValueError(f"{MODEL_NAME} returns {len(vecs[0])}-d vectors; the database expects {EMBED_DIM}")
    return vecs


def embed_missing(course_id: int | None = None, batch: int = 64) -> int:
    """Embed every passage that has no vector yet (optionally only one course's). Returns the count."""
    if not ENABLED:
        return 0
    from .db import Chapter, Section
    done = 0
    while True:
        with SessionLocal.begin() as db:
            q = select(Passage).where(Passage.embedding.is_(None))
            if course_id is not None:
                q = q.join(Section).join(Chapter).where(Chapter.course_id == course_id)
            rows = db.scalars(q.limit(batch)).all()
            if not rows:
                return done
            for p, v in zip(rows, embed([p.text for p in rows])):
                p.embedding = v
            done += len(rows)


def backfill_in_background() -> None:
    def run():
        try:
            n = embed_missing()
            if n:
                log.info("embedded %d existing passages", n)
        except Exception:  # noqa: BLE001
            log.exception("embedding backfill failed; related passages fall back to full-text search")
    threading.Thread(target=run, daemon=True, name="embed-backfill").start()
