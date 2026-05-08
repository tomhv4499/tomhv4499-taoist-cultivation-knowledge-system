"""Parse saved Facebook post HTML snapshots into structured JSONL.

Reads every *.html in data/raw/snapshots/ and joins with data/raw/index.jsonl
to recover canonical URLs. Output: data/raw/posts.jsonl
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
SNAP_DIR = ROOT / "data" / "raw" / "snapshots"
INDEX_PATH = ROOT / "data" / "raw" / "index.jsonl"
OUT_PATH = ROOT / "data" / "raw" / "posts.jsonl"

# Vietnamese hashtag-safe (Latin-extended unicode covers Vietnamese diacritics)
_HASHTAG_RE = re.compile(r"#[\w\u00C0-\u024F\u1E00-\u1EFF]+", re.UNICODE)
_FB_CDN_RE = re.compile(r"scontent[\w\-]*\.f[a-z0-9\-]+\.fbcdn\.net|scontent[\w\-\.]+")


def _extract_text(soup: BeautifulSoup) -> str:
    # Stable-ish: posts ship with data-ad-rendering-role / data-ad-preview hooks
    for sel in [
        {"data-ad-rendering-role": "story_message"},
        {"data-ad-comet-preview": "message"},
        {"data-testid": "post_message"},
    ]:
        node = soup.find("div", attrs=sel)
        if node:
            return node.get_text(separator="\n", strip=True)
    # Fallback: longest dir=auto text block (div or span — video posts use span)
    best = ""
    for el in soup.find_all(["div", "span"], attrs={"dir": "auto"}):
        t = el.get_text(separator="\n", strip=True)
        if len(t) > len(best):
            best = t
    return best


_DATE_ARIA_RE = re.compile(
    r"(20\d{2})|"                              # year 20xx
    r"(tháng\s+\d+)|"                          # Vietnamese: "tháng 5"
    r"(hours?\s+ago|minutes?\s+ago|days?\s+ago|weeks?\s+ago|months?\s+ago|years?\s+ago)|"
    r"(giờ|phút|ngày|tuần|tháng|năm)\s*(?:trước|qua)",  # Vietnamese relative
    re.I,
)


def _extract_timestamp(soup: BeautifulSoup) -> str | None:
    t = soup.find("time")
    if t and t.get("datetime"):
        try:
            return datetime.fromisoformat(t["datetime"].replace("Z", "+00:00")).isoformat()
        except ValueError:
            pass
    # Modern FB uses anchor aria-label for post timestamps. Keep the raw label
    # and let the ingest phase parse it into a date.
    for a in soup.find_all("a"):
        aria = a.get("aria-label") or ""
        if aria and _DATE_ARIA_RE.search(aria):
            return aria
    return None


def _extract_images(soup: BeautifulSoup) -> list[str]:
    urls = []
    for img in soup.find_all("img"):
        src = img.get("src") or ""
        if _FB_CDN_RE.search(src):
            urls.append(src)
    return urls


def parse_one(html: str, post_id: str, url: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    text = _extract_text(soup)
    timestamp = _extract_timestamp(soup)
    image_urls = _extract_images(soup)
    hashtags = _HASHTAG_RE.findall(text)
    if not text and not image_urls:
        return None
    return {
        "post_id": post_id,
        "url": url,
        "timestamp": timestamp,
        "text": text,
        "image_urls": image_urls,
        "hashtags": hashtags,
    }


def _load_url_index() -> dict[str, str]:
    out: dict[str, str] = {}
    if not INDEX_PATH.exists():
        return out
    with INDEX_PATH.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            out[rec["post_id"]] = rec["url"]
    return out


def main():
    files = sorted(SNAP_DIR.glob("*.html"))
    print(f"Parsing {len(files)} HTML snapshots -> {OUT_PATH}")
    url_by_id = _load_url_index()
    written = empty = bad = 0
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as out:
        for fp in files:
            post_id = fp.stem
            url = url_by_id.get(post_id, "")
            try:
                html = fp.read_text(encoding="utf-8")
                rec = parse_one(html, post_id, url)
            except Exception as e:
                print(f"  parse error {post_id}: {type(e).__name__}: {e}")
                bad += 1
                continue
            if rec is None:
                empty += 1
                continue
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            written += 1
    print(f"Wrote {written}, skipped {empty} empty, {bad} parse-errors")


if __name__ == "__main__":
    main()
