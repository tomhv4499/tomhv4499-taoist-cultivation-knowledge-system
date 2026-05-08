"""Load normalized posts into SQLite with FTS5 full-text search.

Schema:
  posts(post_id, url, date, text, image_count, hashtags_json)
  posts_fts — FTS5 virtual table over (post_id, text, hashtags)

Run after normalize.py.
"""
import json
import sqlite3
import sys
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
IN_PATH = ROOT / "data" / "clean" / "posts_normalized.jsonl"
DB_PATH = ROOT / "data" / "clean" / "posts.db"


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        DROP TABLE IF EXISTS posts_fts;
        DROP TABLE IF EXISTS posts;

        CREATE TABLE posts (
            post_id      TEXT PRIMARY KEY,
            url          TEXT,
            date         TEXT,
            text         TEXT NOT NULL,
            image_count  INTEGER DEFAULT 0,
            hashtags     TEXT DEFAULT '[]'
        );

        CREATE VIRTUAL TABLE posts_fts USING fts5(
            post_id UNINDEXED,
            text,
            hashtags,
            content='posts',
            content_rowid='rowid'
        );
    """)


def _load(conn: sqlite3.Connection, records: list[dict]) -> int:
    rows = [
        (
            r["post_id"],
            r.get("url", ""),
            r.get("date"),
            r["text"],
            len(r.get("image_urls") or []),
            json.dumps(r.get("hashtags") or [], ensure_ascii=False),
        )
        for r in records
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO posts(post_id, url, date, text, image_count, hashtags) VALUES (?,?,?,?,?,?)",
        rows,
    )
    # populate FTS index
    conn.execute("INSERT INTO posts_fts(posts_fts) VALUES ('rebuild')")
    return len(rows)


def main() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    records = [
        json.loads(ln)
        for ln in IN_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    with sqlite3.connect(DB_PATH) as conn:
        _create_schema(conn)
        n = _load(conn, records)
        count = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        date_range = conn.execute(
            "SELECT MIN(date), MAX(date) FROM posts WHERE date IS NOT NULL"
        ).fetchone()
    print(f"Inserted {n} rows, DB count: {count}, date range: {date_range[0]} → {date_range[1]}")
    print(f"Database: {DB_PATH}")


if __name__ == "__main__":
    main()
