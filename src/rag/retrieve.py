"""Hybrid retrieval: ChromaDB dense search + SQLite FTS5 keyword search.

Pipeline:
  1. Embed query with BGE-M3 → Chroma top-30
  2. SQLite FTS5 BM25 → top-30
  3. Union, dedupe by post_id, rerank with BGE reranker → top-8
"""
import sqlite3
import sys
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "clean" / "posts.db"
CHROMA_DIR = ROOT / "data" / "chroma"

_model = None
_reranker = None
_col = None


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer("BAAI/bge-m3", device="cpu")
    return _model


def _get_reranker():
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder("BAAI/bge-reranker-v2-m3", device="cpu")
    return _reranker


def _get_col():
    global _col
    if _col is None:
        import chromadb
        client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _col = client.get_collection("posts")
    return _col


def _chroma_search(query: str, n: int = 30) -> list[dict]:
    model = _get_model()
    col = _get_col()
    emb = model.encode(query, normalize_embeddings=True).tolist()
    res = col.query(query_embeddings=[emb], n_results=min(n, col.count()),
                    include=["documents", "metadatas", "distances"])
    out = []
    seen = set()
    for meta, dist in zip(res["metadatas"][0], res["distances"][0]):
        pid = meta["post_id"]
        if pid in seen:
            continue
        seen.add(pid)
        # store chunk text temporarily; _enrich_full_text replaces it with full post
        out.append({"post_id": pid, "text": "", "score": 1 - dist,
                    "date": meta.get("date", ""), "url": meta.get("url", "")})
    return out


def _enrich_full_text(hits: list[dict]) -> None:
    """Replace hit text with full post text from SQLite (in-place)."""
    if not hits:
        return
    ids = [h["post_id"] for h in hits]
    placeholders = ",".join("?" * len(ids))
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        f"SELECT post_id, text FROM posts WHERE post_id IN ({placeholders})", ids
    ).fetchall()
    conn.close()
    full = {r[0]: r[1] for r in rows}
    for h in hits:
        h["text"] = full.get(h["post_id"], h["text"])


def _fts_search(query: str, n: int = 30) -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        """SELECT p.post_id, p.text, p.date, p.url,
                  bm25(posts_fts) AS score
           FROM posts_fts
           JOIN posts p ON p.post_id = posts_fts.post_id
           WHERE posts_fts MATCH ?
           ORDER BY score
           LIMIT ?""",
        (query, n),
    ).fetchall()
    conn.close()
    return [{"post_id": r[0], "text": r[1], "date": r[2] or "",
             "url": r[3] or "", "score": -r[4]} for r in rows]


def retrieve_all(query: str) -> list[dict]:
    """Return all FTS matches sorted by BM25, no reranking (for map-reduce mode)."""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        """SELECT p.post_id, p.text, p.date, p.url,
                  bm25(posts_fts) AS score
           FROM posts_fts
           JOIN posts p ON p.post_id = posts_fts.post_id
           WHERE posts_fts MATCH ?
           ORDER BY score""",
        (query,),
    ).fetchall()
    conn.close()
    return [{"post_id": r[0], "text": r[1], "date": r[2] or "",
             "url": r[3] or "", "score": -r[4]} for r in rows]


def retrieve(query: str, top_k: int = 8) -> list[dict]:
    dense = _chroma_search(query)
    try:
        sparse = _fts_search(query)
    except Exception:
        sparse = []

    # union by post_id; sparse carries full text so prefer it when present
    by_id: dict[str, dict] = {}
    for hit in dense:
        by_id[hit["post_id"]] = hit
    for hit in sparse:
        pid = hit["post_id"]
        # keep sparse (full text + BM25 score) but upgrade score if dense was higher
        if pid in by_id and by_id[pid]["score"] > hit["score"]:
            hit["score"] = by_id[pid]["score"]
        by_id[pid] = hit

    candidates = list(by_id.values())
    if not candidates:
        return []

    # fill full post text for any dense-only hits (no FTS match)
    _enrich_full_text([c for c in candidates if not c["text"]])

    # rerank on first 1500 chars of full post (enough signal, not truncated mid-sentence)
    reranker = _get_reranker()
    pairs = [(query, c["text"][:1500]) for c in candidates]
    scores = reranker.predict(pairs)
    for c, s in zip(candidates, scores):
        c["rerank_score"] = float(s)

    candidates.sort(key=lambda x: x["rerank_score"], reverse=True)
    return candidates[:top_k]
