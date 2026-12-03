#!/usr/bin/env python3
"""SQLite-backed embedding store using text-embedding-3-large API."""

import sqlite3
import threading
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
from openai import OpenAI
from config_template import DEFAULT_EMBEDDING_MODEL
from core.service_errors import ServiceRequestError

logger = logging.getLogger("pipeline")


class EmbedStore:

    def __init__(self, db_path: str, api_key: str, base_url: str,
                 model: str = DEFAULT_EMBEDDING_MODEL):
        self.db_path = db_path
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self._dim = None
        self._cache_terms = None
        self._cache_matrix = None
        self._init_db()

    def _client(self) -> OpenAI:
        return OpenAI(api_key=self.api_key, base_url=self.base_url)

    def _init_db(self):
        service_identity = hashlib.sha256(
            f"{self.base_url.rstrip('/')}|{self.model}".encode("utf-8")
        ).hexdigest()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS embeddings (term TEXT PRIMARY KEY, emb BLOB NOT NULL, dim INTEGER NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            row = conn.execute("SELECT value FROM meta WHERE key='service_identity'").fetchone()
            has_embeddings = conn.execute("SELECT 1 FROM embeddings LIMIT 1").fetchone() is not None
            if has_embeddings and (not row or row[0] != service_identity):
                conn.execute("DELETE FROM embeddings")
                self._cache_terms = None
                self._cache_matrix = None
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('service_identity', ?)",
                (service_identity,),
            )
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('model', ?)", (self.model,))
            row = conn.execute("SELECT dim FROM embeddings LIMIT 1").fetchone()
            if row:
                self._dim = row[0]

    @property
    def is_built(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] > 0

    @property
    def count(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]

    def _encode(self, texts: list) -> np.ndarray:
        client = None
        try:
            client = self._client()
            resp = client.embeddings.create(model=self.model, input=texts)
        except Exception as exc:
            raise ServiceRequestError(
                "embedding", self.base_url, self.model, exc, secrets=(self.api_key,),
            ) from exc
        finally:
            if client is not None:
                client.close()
        usage = getattr(resp, "usage", None)
        total_tokens = getattr(usage, "total_tokens", 0) or 0
        prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
        completion_tokens = getattr(usage, "completion_tokens", 0) or 0
        logger.info(
            "[embedding] total_tokens=%s prompt_tokens=%s completion_tokens=%s inputs=%s",
            total_tokens, prompt_tokens, completion_tokens, len(texts),
        )
        result = np.array([d.embedding for d in resp.data], dtype=np.float32)
        if self._dim is None:
            self._dim = result.shape[1]
        return result

    def _encode_batch(self, batch: list, idx: int) -> tuple:
        return idx, self._encode(batch)

    def build(self, terms: list, batch_size: int = 256, progress: callable = None, workers: int = 8):
        with sqlite3.connect(self.db_path) as conn:
            existing = set(r[0] for r in conn.execute("SELECT term FROM embeddings").fetchall())
        new_terms = [t for t in terms if t not in existing]
        if not new_terms:
            return

        batches = {i: new_terms[i:i + batch_size] for i in range(0, len(new_terms), batch_size)}
        total = len(new_terms)

        db_lock = threading.Lock()
        done_count = [0]

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(self._encode_batch, batch, idx): idx for idx, batch in batches.items()}
            for fut in as_completed(futures):
                idx, vec = fut.result()
                batch = batches[idx]
                rows = [(t, v.tobytes(), vec.shape[1]) for t, v in zip(batch, vec)]
                with db_lock:
                    with sqlite3.connect(self.db_path) as conn:
                        conn.executemany("INSERT OR REPLACE INTO embeddings (term, emb, dim) VALUES (?, ?, ?)", rows)
                done_count[0] += len(batch)
                if progress:
                    progress("loading", min(done_count[0], total), total,
                             f"术语向量库: {min(done_count[0], total)}/{total}")

    def sync(self, terms: list, batch_size: int = 256, progress: callable = None, workers: int = 8) -> tuple:
        """Sync DB to exactly match `terms`: add new entries, remove stale ones.

        Returns (added, removed) counts.
        """
        term_set = set(terms)
        with sqlite3.connect(self.db_path) as conn:
            existing = set(r[0] for r in conn.execute("SELECT term FROM embeddings").fetchall())
            to_remove = existing - term_set
            if to_remove:
                conn.executemany("DELETE FROM embeddings WHERE term = ?", [(t,) for t in to_remove])

        to_add = [t for t in terms if t not in existing]
        if to_add:
            self.build(to_add, batch_size=batch_size, progress=progress, workers=workers)

        if to_remove or to_add:
            self._cache_terms = None
            self._cache_matrix = None

        return len(to_add), len(to_remove)

    def search(self, queries: list) -> list:
        if self._cache_terms is None and self.count == 0:
            return [("", 0.0)] * len(queries)
        query_vecs = self._encode(queries)
        if self._cache_terms is None:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute("SELECT term, emb FROM embeddings").fetchall()
            self._cache_terms = [r[0] for r in rows]
            self._cache_matrix = np.vstack(
                [np.frombuffer(r[1], dtype=np.float32).reshape(1, -1) for r in rows]
            )
        sim = query_vecs @ self._cache_matrix.T
        results = []
        for i in range(len(queries)):
            best = int(np.argmax(sim[i]))
            results.append((self._cache_terms[best], round(float(sim[i][best]), 3)))
        return results
