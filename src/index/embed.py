"""Embed posts with BAAI/bge-m3 and persist to ChromaDB.

Chunking strategy:
  - Posts ≤ 800 chars: one chunk = one post
  - Longer posts: recursive split on \\n\\n → \\n → 600-char windows
    with 80-char overlap; each chunk tagged with chunk_idx

Metadata stored per chunk: post_id, chunk_idx, date, url, hashtags (CSV).
Run once; subsequent runs skip already-indexed post_ids.
"""
import json
import re
import sys
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
JSONL_PATH = ROOT / "data" / "clean" / "posts_normalized.jsonl"
CHROMA_DIR = ROOT / "data" / "chroma"

CHUNK_SIZE = 600
CHUNK_OVERLAP = 80
EMBED_BATCH = 32
MODEL_NAME = "BAAI/bge-m3"


def _split_text(text: str) -> list[str]:
    if len(text) <= CHUNK_SIZE:
        return [text]
    # try paragraph splits first
    for sep in ("\n\n", "\n", ". ", " "):
        parts = text.split(sep)
        chunks, buf = [], ""
        for part in parts:
            candidate = (buf + sep + part).lstrip(sep) if buf else part
            if len(candidate) <= CHUNK_SIZE:
                buf = candidate
            else:
                if buf:
                    chunks.append(buf)
                buf = part
        if buf:
            chunks.append(buf)
        if all(len(c) <= CHUNK_SIZE for c in chunks):
            # add overlap: prepend tail of previous chunk
            result = []
            for i, c in enumerate(chunks):
                if i > 0:
                    overlap = chunks[i - 1][-CHUNK_OVERLAP:]
                    c = overlap + " " + c
                result.append(c[:CHUNK_SIZE + CHUNK_OVERLAP])
            return result
    # hard split fallback
    return [text[i : i + CHUNK_SIZE] for i in range(0, len(text), CHUNK_SIZE - CHUNK_OVERLAP)]


def main() -> None:
    import chromadb
    from sentence_transformers import SentenceTransformer

    records = [
        json.loads(ln)
        for ln in JSONL_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    print(f"Loaded {len(records)} posts")

    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    col = client.get_or_create_collection(
        name="posts",
        metadata={"hnsw:space": "cosine"},
    )

    existing_ids: set[str] = set()
    if col.count() > 0:
        existing_ids = set(col.get(include=[])["ids"])
        print(f"Already indexed: {len(existing_ids)} chunks — skipping those posts")

    print(f"Loading model {MODEL_NAME} …")
    model = SentenceTransformer(MODEL_NAME, device="cpu")

    ids, texts, metas = [], [], []
    for rec in records:
        post_id = rec["post_id"]
        chunks = _split_text(rec["text"])
        for idx, chunk in enumerate(chunks):
            chunk_id = f"{post_id}_{idx}"
            if chunk_id in existing_ids:
                continue
            ids.append(chunk_id)
            texts.append(chunk)
            metas.append({
                "post_id": post_id,
                "chunk_idx": idx,
                "date": rec.get("date") or "",
                "url": rec.get("url") or "",
                "hashtags": ",".join(rec.get("hashtags") or []),
            })

    if not ids:
        print("Nothing new to embed.")
        return

    print(f"Embedding {len(ids)} chunks in batches of {EMBED_BATCH} …")
    for start in range(0, len(ids), EMBED_BATCH):
        batch_ids = ids[start : start + EMBED_BATCH]
        batch_texts = texts[start : start + EMBED_BATCH]
        batch_metas = metas[start : start + EMBED_BATCH]
        embeddings = model.encode(
            batch_texts, normalize_embeddings=True, show_progress_bar=False
        ).tolist()
        col.add(ids=batch_ids, documents=batch_texts, embeddings=embeddings, metadatas=batch_metas)
        if (start // EMBED_BATCH) % 10 == 0:
            print(f"  {start + len(batch_ids)}/{len(ids)}")

    print(f"Done. Collection size: {col.count()} chunks")


if __name__ == "__main__":
    main()
