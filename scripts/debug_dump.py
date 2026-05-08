"""Diagnostic: scrape a page, dump first N top-level article HTMLs unfiltered,
and print why each one passes or fails the post-vs-comment filter."""
import argparse
import asyncio
import sys
from pathlib import Path

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.scrape.fb_scraper import _POST_LINK_RE, AUTH_STATE  # noqa: E402

DUMP_DIR = ROOT / "data" / "raw" / "debug_dumps"


def diagnose(html: str, slug: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    anchors = soup.find_all("a", href=True)
    candidates = []
    for a in anchors:
        href = a["href"]
        if not _POST_LINK_RE.search(href):
            continue
        candidates.append({
            "href": href[:140],
            "has_comment_id": "comment_id" in href,
            "on_slug_path": f"/{slug}/" in href.split("?")[0],
            "has_aria_label": bool(a.get("aria-label")),
            "aria_label": (a.get("aria-label") or "")[:80],
        })
    return {
        "size": len(html),
        "n_anchors": len(anchors),
        "n_post_link_anchors": len(candidates),
        "n_time_tags": len(soup.find_all("time")),
        "n_img_tags": len(soup.find_all("img")),
        "n_h2_tags": len(soup.find_all("h2")),
        "candidates": candidates[:5],
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True)
    ap.add_argument("--n", type=int, default=5, help="Dump first N top-level articles")
    ap.add_argument("--scrolls", type=int, default=3, help="Scroll N times before dumping")
    args = ap.parse_args()

    DUMP_DIR.mkdir(parents=True, exist_ok=True)
    if not AUTH_STATE.exists():
        print(f"ERROR: {AUTH_STATE} missing. Run scripts/login_once.py first.")
        sys.exit(1)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(AUTH_STATE),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()
        url = f"https://www.facebook.com/{args.page}/"
        print(f"Navigating to {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(6)
        for i in range(args.scrolls):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(4)
            print(f"  scroll {i+1}/{args.scrolls}")

        htmls = await page.evaluate(
            """() => {
              const all = Array.from(document.querySelectorAll('[role="article"]'));
              return {
                total: all.length,
                top_level_html: all
                  .filter(el => !el.parentElement.closest('[role="article"]'))
                  .map(el => el.outerHTML)
              };
            }"""
        )
        print(f"\ntotal [role=article] = {htmls['total']}")
        print(f"top-level [role=article] = {len(htmls['top_level_html'])}")

        for idx, html in enumerate(htmls["top_level_html"][: args.n]):
            fp = DUMP_DIR / f"raw_{idx:02d}.html"
            fp.write_text(html, encoding="utf-8")
            d = diagnose(html, args.page)
            print(f"\n--- article {idx} ({fp.name}) ---")
            print(f"  size={d['size']}  anchors={d['n_anchors']}  post_link_anchors={d['n_post_link_anchors']}  time={d['n_time_tags']}  img={d['n_img_tags']}  h2={d['n_h2_tags']}")
            for c in d["candidates"]:
                print(f"  -> href={c['href']}")
                print(f"     comment_id={c['has_comment_id']}  on_slug={c['on_slug_path']}  aria={c['has_aria_label']!s:5} ({c['aria_label']!r})")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
