"""Deep diagnostic: replicates fetch_one's flow and reports what _FETCH_JS
actually selects vs what's in the DOM. Tells us where the target post lives."""
import argparse
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.scrape.fb_scraper import AUTH_STATE, _post_id_from_url  # noqa: E402

DUMP = ROOT / "data" / "raw" / "debug_capture"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--needle", default="Hàn Thực", help="Text expected in the real post")
    args = ap.parse_args()

    DUMP.mkdir(parents=True, exist_ok=True)
    pid = _post_id_from_url(args.url) or ""
    print(f"target_pid = {pid}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(AUTH_STATE),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()

        wait_until = "domcontentloaded" if "/videos/" in args.url else "networkidle"
        await page.goto(args.url, wait_until=wait_until, timeout=60000)
        await page.wait_for_function(
            "(pid) => location.href.includes(pid)", arg=pid, timeout=10000
        )
        try:
            await page.wait_for_function(
                """(pid) => Array.from(document.querySelectorAll('a[href]'))
                    .some(a => a.href.includes(pid))""",
                arg=pid, timeout=25000,
            )
        except Exception:
            print("  WARN: no anchor with target pid appeared in 25s")
        await page.evaluate("window.scrollBy(0, 600)")
        await asyncio.sleep(2)

        info = await page.evaluate(
            """(args) => {
              const pid = args.pid;
              const needle = args.needle;
              const out = {url: location.href, title: document.title};
              // 1) where does the needle text live?
              const allText = document.body.innerText || '';
              out.needle_in_body = allText.includes(needle);
              out.needle_count_in_html = (document.body.outerHTML.match(new RegExp(needle, 'g')) || []).length;
              // 2) anchors matching pid
              const anchors = Array.from(document.querySelectorAll('a[href]'))
                .filter(a => a.href.includes(pid));
              out.n_anchors_with_pid = anchors.length;
              out.anchor_samples = anchors.slice(0, 5).map(a => {
                const article = a.closest('[role="article"]');
                return {
                  href_tail: a.href.slice(-80),
                  aria_label: (a.getAttribute('aria-label') || '').slice(0, 60),
                  text: (a.textContent || '').trim().slice(0, 60),
                  in_article: !!article,
                  article_size: article ? article.outerHTML.length : 0,
                  article_text_snip: article ? (article.innerText || '').slice(0, 120) : null,
                };
              });
              // 3) story_message inventory
              const stories = Array.from(document.querySelectorAll('[data-ad-rendering-role="story_message"]'));
              out.n_story_messages = stories.length;
              out.story_samples = stories.map((sm, i) => {
                const text = (sm.innerText || '').slice(0, 200);
                // walk up; record nearest [role="article"] and find the closest anchor with target pid
                let inArticle = null;
                let n = sm;
                while (n.parentElement) {
                  n = n.parentElement;
                  if (n.matches && n.matches('[role="article"]')) { inArticle = true; break; }
                }
                if (inArticle === null) inArticle = false;
                // does any ancestor contain a pid anchor?
                let pidAncestorDistance = -1;
                n = sm;
                for (let d = 0; d < 30 && n.parentElement; d++) {
                  n = n.parentElement;
                  const has = Array.from(n.querySelectorAll('a[href]'))
                    .some(a => a.href.includes(pid));
                  if (has) { pidAncestorDistance = d + 1; break; }
                }
                return {idx: i, text_snippet: text, has_needle: text.includes(needle),
                        in_role_article: inArticle, pid_ancestor_distance: pidAncestorDistance};
              });
              return out;
            }""",
            {"pid": pid, "needle": args.needle},
        )

        # Pretty print
        print(f"\nlocation.href = {info['url']}")
        print(f"document.title = {info['title']}")
        print(f"needle '{args.needle}' in body innerText = {info['needle_in_body']}")
        print(f"needle '{args.needle}' count in body outerHTML = {info['needle_count_in_html']}")
        print(f"\nAnchors with target pid: {info['n_anchors_with_pid']}")
        for s in info["anchor_samples"]:
            print(f"  href_tail={s['href_tail']}")
            print(f"    aria={s['aria_label']!r} text={s['text']!r}")
            print(f"    in_article={s['in_article']} article_size={s['article_size']}")
            print(f"    article_text_snip={s['article_text_snip']!r}")
        print(f"\nstory_message divs: {info['n_story_messages']}")
        for s in info["story_samples"]:
            print(f"  [{s['idx']}] in_role_article={s['in_role_article']}  pid_ancestor_distance={s['pid_ancestor_distance']}  has_needle={s['has_needle']}")
            print(f"    snippet: {s['text_snippet']!r}")

        # Save full body
        body = await page.evaluate("document.body.outerHTML")
        (DUMP / "full_body.html").write_text(body, encoding="utf-8")
        print(f"\nfull body saved: {len(body)} bytes -> {DUMP / 'full_body.html'}")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
