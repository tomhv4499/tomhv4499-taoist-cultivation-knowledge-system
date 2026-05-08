"""OCR enrichment for posts with short text and image attachments.

Only runs on posts where len(text) < 30 and image_urls is non-empty.
Downloads the first image, runs tesseract -l vie, appends OCR result to text.
Updates posts_normalized.jsonl in-place.

Requires: tesseract installed with Vietnamese language pack (tesseract-vie).
"""
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

try:
    import pytesseract
    from PIL import Image
    _OCR_AVAILABLE = True
except ImportError:
    _OCR_AVAILABLE = False

ROOT = Path(__file__).resolve().parents[2]
JSONL_PATH = ROOT / "data" / "clean" / "posts_normalized.jsonl"

_HEADERS = {"User-Agent": "Mozilla/5.0"}


def _ocr_image_url(url: str) -> str:
    req = urllib.request.Request(url, headers=_HEADERS)
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            tmp_path.write_bytes(resp.read())
        img = Image.open(tmp_path)
        return pytesseract.image_to_string(img, lang="vie").strip()
    except Exception as e:
        return f"[OCR error: {e}]"
    finally:
        tmp_path.unlink(missing_ok=True)


def main() -> None:
    if not _OCR_AVAILABLE:
        print("pytesseract / Pillow not installed — skipping OCR")
        return

    records = [json.loads(ln) for ln in JSONL_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    candidates = [r for r in records if len(r.get("text", "")) < 30 and r.get("image_urls")]
    print(f"OCR candidates: {len(candidates)} / {len(records)}")

    enriched = 0
    for rec in candidates:
        url = rec["image_urls"][0]
        ocr_text = _ocr_image_url(url)
        if ocr_text and not ocr_text.startswith("[OCR error"):
            rec["text"] = (rec["text"] + "\n" + ocr_text).strip()
            enriched += 1
            print(f"  {rec['post_id'][:30]}  ocr_chars={len(ocr_text)}")

    JSONL_PATH.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    print(f"Enriched {enriched} records")


if __name__ == "__main__":
    main()
