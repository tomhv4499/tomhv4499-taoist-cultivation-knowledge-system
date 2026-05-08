"""Normalize raw posts.jsonl → data/clean/posts_normalized.jsonl.

Steps:
1. Unicode NFC + strip zero-width chars
2. Collapse whitespace
3. Re-extract hashtags from normalized text
4. Decode date from pfbid (96% coverage; null for numeric/video IDs)
5. Dedupe by SHA-256 of normalized text (keep first occurrence by date)
"""
import base64
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
IN_PATH = ROOT / "data" / "raw" / "posts.jsonl"
OUT_DIR = ROOT / "data" / "clean"
OUT_PATH = OUT_DIR / "posts_normalized.jsonl"

_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_MULTI_BLANK = re.compile(r"\n{3,}")
_HASHTAG_RE = re.compile(r"#[\w\u00C0-\u024F\u1E00-\u1EFF]+", re.UNICODE)

# pfbid timestamp decoding
_FB_EPOCH_MS = 1388534400000  # ~2014-01-01 UTC
_FBID_MIN = int((datetime(2012, 1, 1, tzinfo=timezone.utc).timestamp() * 1000 - _FB_EPOCH_MS)) << 22
_FBID_MAX = int((datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000 - _FB_EPOCH_MS)) << 22


def _pfbid_to_date(post_id: str) -> str | None:
    if not post_id.startswith("pfbid"):
        return None
    b64 = post_id.removeprefix("pfbid").replace("-", "+").replace("_", "/")
    b64 += "=" * ((-len(b64)) % 4)
    try:
        raw = base64.b64decode(b64)
    except Exception:
        return None
    today = datetime.now(tz=timezone.utc).date()
    for i in range(len(raw) - 7):
        val = int.from_bytes(raw[i : i + 8], "big")
        if _FBID_MIN <= val <= _FBID_MAX:
            ts_ms = (val >> 22) + _FB_EPOCH_MS
            d = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date()
            if d <= today:
                return str(d)
    return None


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = _ZERO_WIDTH.sub("", text)
    # collapse runs of 3+ newlines to 2
    text = _MULTI_BLANK.sub("\n\n", text)
    # strip trailing whitespace per line
    text = "\n".join(ln.rstrip() for ln in text.splitlines())
    return text.strip()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records = []
    for ln in IN_PATH.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            records.append(json.loads(ln))

    seen_hashes: set[str] = set()
    written = dupes = 0

    with OUT_PATH.open("w", encoding="utf-8") as out:
        # sort by decoded date so dedup keeps the earliest version
        def _sort_key(r):
            return _pfbid_to_date(r["post_id"]) or "9999-99-99"

        for rec in sorted(records, key=_sort_key):
            text = _normalize_text(rec.get("text") or "")
            if not text:
                continue
            h = hashlib.sha256(text.encode()).hexdigest()
            if h in seen_hashes:
                dupes += 1
                continue
            seen_hashes.add(h)

            date = _pfbid_to_date(rec["post_id"])
            hashtags = _HASHTAG_RE.findall(text)

            out.write(
                json.dumps(
                    {
                        "post_id": rec["post_id"],
                        "url": rec.get("url", ""),
                        "date": date,
                        "text": text,
                        "image_urls": rec.get("image_urls", []),
                        "hashtags": hashtags,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            written += 1

    print(f"Wrote {written} records, dropped {dupes} duplicates -> {OUT_PATH}")


if __name__ == "__main__":
    main()
