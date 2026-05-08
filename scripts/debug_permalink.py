"""Diagnostic: navigate to a single FB post permalink and dump diagnostics
about every top-level [role=article] + locate story_message blocks anywhere."""
import argparse
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.scrape.fb_scraper import AUTH_STATE  # noqa: E402

DUMP_DIR = ROOT / "data" / "raw" / "debug_permalink"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    args = ap.parse_args()

    DUMP_DIR.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(AUTH_STATE),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()
        print(f"goto {args.url}")
        await page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.wait_for_selector('[role="article"]', timeout=15000)
        except Exception:
            print("no article appeared")
        await page.evaluate("window.scrollBy(0, 600)")
        await asyncio.sleep(5)
        # Also wait for story_message specifically — long timeout to see if it ever shows
        try:
            await page.wait_for_selector('[data-ad-rendering-role="story_message"]', timeout=10000)
            print("story_message FOUND on page")
        except Exception:
            print("story_message NEVER appeared")

        # Save full body HTML
        body = await page.evaluate("document.body.outerHTML")
        (DUMP_DIR / "full_body.html").write_text(body, encoding="utf-8")
        print(f"wrote full body: {len(body)} bytes")

        # Inventory of top-level articles
        info = await page.evaluate("""
        () => {
          const all = Array.from(document.querySelectorAll('[role="article"]'));
          const tops = all.filter(el => !el.parentElement.closest('[role="article"]'));
          const sm = document.querySelectorAll('[data-ad-rendering-role="story_message"]').length;
          return {
            total_articles: all.length,
            top_articles: tops.length,
            story_message_count: sm,
            tops: tops.map((el, i) => {
              const html = el.outerHTML;
              const hasStory = !!el.querySelector('[data-ad-rendering-role="story_message"]');
              const headings = el.querySelectorAll('h2, h3, h4').length;
              const times = el.querySelectorAll('time').length;
              const imgs = el.querySelectorAll('img').length;
              return {i, size: html.length, hasStory, headings, times, imgs};
            })
          };
        }
        """)
        print(f"\ntotal articles: {info['total_articles']}")
        print(f"top-level articles: {info['top_articles']}")
        print(f"story_message divs anywhere: {info['story_message_count']}")
        print()
        for t in info["tops"]:
            print(f"  top[{t['i']}] size={t['size']} story={t['hasStory']} h={t['headings']} time={t['times']} img={t['imgs']}")

        # Save each top-level article separately
        htmls = await page.evaluate("""
        () => {
          const all = Array.from(document.querySelectorAll('[role="article"]'));
          return all.filter(el => !el.parentElement.closest('[role="article"]'))
                   .map(el => el.outerHTML);
        }
        """)
        for i, h in enumerate(htmls):
            (DUMP_DIR / f"top_{i:02d}.html").write_text(h, encoding="utf-8")
        print(f"wrote {len(htmls)} top-level articles to {DUMP_DIR}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
