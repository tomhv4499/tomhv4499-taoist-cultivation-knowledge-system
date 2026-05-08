"""Topic discovery with BERTopic, using cached BGE-M3 embeddings from Chroma.

Workflow:
1. Pull all chunk embeddings + documents from ChromaDB
2. Dedupe to one chunk per post (chunk_idx == 0) to avoid topic bias from long posts
3. Fit BERTopic (UMAP + HDBSCAN) — no re-embedding needed
4. For each topic: send top-5 representative texts to Gemini for a 1-sentence
   Vietnamese label + 2-4 word topic name
5. Save data/topics/topics.json

Rate-limit: 4s spacing between Gemini calls; exponential backoff on 429.
"""
import json
import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

CHROMA_DIR = ROOT / "data" / "chroma"
TOPICS_DIR = ROOT / "data" / "topics"
TOPICS_PATH = TOPICS_DIR / "topics.json"

_GEMINI_PROMPT = """\
Dưới đây là một số đoạn văn từ các bài viết trên mạng xã hội về tâm linh, \
phong thuỷ và triết học Việt Nam. Hãy:
1. Tóm tắt chủ đề chung trong 1 câu tiếng Việt ngắn gọn.
2. Đề xuất nhãn chủ đề 2-4 từ tiếng Việt.

Trả lời theo định dạng JSON: {{"label": "...", "summary": "..."}}

Các đoạn văn:
{texts}"""


def _call_gemini(texts: list[str], api_key: str) -> dict:
    from google import genai

    client = genai.Client(api_key=api_key)
    prompt = _GEMINI_PROMPT.format(texts="\n---\n".join(texts[:5]))

    for attempt in range(4):
        try:
            resp = client.models.generate_content(
                model="gemini-2.0-flash", contents=prompt
            )
            raw = resp.text.strip()
            raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            return json.loads(raw)
        except Exception as e:
            if "429" in str(e) or "quota" in str(e).lower():
                wait = 4 * (2 ** attempt)
                print(f"    rate-limit, waiting {wait}s …")
                time.sleep(wait)
            else:
                print(f"    Gemini error: {e}")
                return {"label": "Không xác định", "summary": str(e)}
    return {"label": "Không xác định", "summary": "Exceeded retries"}


def main() -> None:
    import chromadb
    import numpy as np
    from bertopic import BERTopic
    from sklearn.cluster import HDBSCAN
    from umap import UMAP

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        print("ERROR: GEMINI_API_KEY not set in .env")
        sys.exit(1)

    # 1. Pull embeddings from Chroma (chunk_idx == 0 only → one per post)
    print("Loading embeddings from Chroma …")
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    col = client.get_collection("posts")

    result = col.get(include=["embeddings", "documents", "metadatas"])
    all_ids = result["ids"]
    all_embs = result["embeddings"]
    all_docs = result["documents"]
    all_meta = result["metadatas"]

    # keep only first chunk per post
    keep = [i for i, m in enumerate(all_meta) if m.get("chunk_idx", 0) == 0]
    embs = np.array([all_embs[i] for i in keep], dtype=np.float32)
    docs = [all_docs[i] for i in keep]
    post_ids = [all_meta[i]["post_id"] for i in keep]
    print(f"Using {len(docs)} post-level embeddings")

    # 2. Fit BERTopic
    min_topic_size = max(5, len(docs) // 80)
    print(f"Fitting BERTopic (min_topic_size={min_topic_size}) …")
    umap_model = UMAP(n_neighbors=15, n_components=5, metric="cosine", random_state=42)
    hdbscan_model = HDBSCAN(min_cluster_size=min_topic_size, metric="euclidean")
    topic_model = BERTopic(
        umap_model=umap_model,
        hdbscan_model=hdbscan_model,
        language="multilingual",
        calculate_probabilities=False,
        verbose=True,
    )
    topics, _ = topic_model.fit_transform(docs, embeddings=embs)

    topic_ids = sorted(set(topics))
    if -1 in topic_ids:
        topic_ids.remove(-1)
    print(f"Found {len(topic_ids)} topics ({topics.count(-1)} outliers)")

    # 3. Label each topic from BERTopic's keyword extraction (no API needed)
    TOPICS_DIR.mkdir(parents=True, exist_ok=True)
    output = []
    for tid in topic_ids:
        member_indices = [i for i, t in enumerate(topics) if t == tid]
        keywords = [w for w, _ in topic_model.get_topic(tid)[:6]]
        label = " · ".join(keywords[:4])
        summary = "Top keywords: " + ", ".join(keywords)
        output.append({
            "topic_id": tid,
            "label": label,
            "summary": summary,
            "size": len(member_indices),
            "member_post_ids": [post_ids[i] for i in member_indices],
        })
        print(f"  Topic {tid} ({len(member_indices)} posts): {label}")

    TOPICS_PATH.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved {len(output)} topics → {TOPICS_PATH}")


if __name__ == "__main__":
    main()
