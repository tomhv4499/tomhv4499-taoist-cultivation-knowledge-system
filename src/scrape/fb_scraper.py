"""Two-phase Facebook scraper.

Phase A (discover): Scroll the profile feed, harvest unique post permalinks
(URLs matching /<slug>/(posts|videos|photos|permalink.php|story.php)/...).
Profile feeds may contain only comment-activity wrappers, but those still
reference the underlying post URL — that is enough for discovery.

Phase B (fetch): Visit each post URL directly. Find the top-level article
authored by <slug> and snapshot its outerHTML.

Both phases are resumable: discovered URLs persist to `post_urls.txt`,
fetched posts append to `index.jsonl`.

Usage:
    python -m src.scrape.fb_scraper --page <slug>
    python -m src.scrape.fb_scraper --page <slug> --discover-only
    python -m src.scrape.fb_scraper --page <slug> --fetch-only
"""
import argparse
import asyncio
import json
import random
import re
import sys
import time
import urllib.parse as urlparse_mod
from pathlib import Path

from playwright.async_api import Page, async_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"
SNAP_DIR = RAW_DIR / "snapshots"
INDEX_PATH = RAW_DIR / "index.jsonl"
URLS_PATH = RAW_DIR / "post_urls.txt"
AUTH_STATE = ROOT / "auth_state.json"

_POST_LINK_RE = re.compile(r"/(posts|videos|photos|permalink\.php|story\.php)(/|\?)")


def _post_id_from_url(url: str) -> str | None:
    """Extract a useful post identifier from any FB URL form.

    Handles `/posts/<pfbid>`, `/videos/<id>`, `/photos/<id>`,
    `permalink.php?story_fbid=...`, `story.php?story_fbid=...`. The previous
    implementation returned 'permalink.php' for permalink URLs, which
    silently broke the pfbid-substring redirect check.
    """
    if not url:
        return None
    parsed = urlparse_mod.urlparse(url)
    qs = urlparse_mod.parse_qs(parsed.query)
    for key in ("story_fbid", "fbid"):
        if key in qs and qs[key]:
            return qs[key][0]
    parts = [p for p in parsed.path.rstrip("/").split("/") if p]
    if parts:
        tail = parts[-1]
        # Skip endpoint names like "permalink.php" or "story.php"
        if tail in {"permalink.php", "story.php"}:
            return None
        return tail
    return None


def _canonicalize(url: str) -> str:
    """Strip query string + trailing slash. Keep scheme+host+path."""
    return url.split("?")[0].rstrip("/")


def _load_lines(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()}


def _persist_urls(urls: set[str]) -> None:
    URLS_PATH.parent.mkdir(parents=True, exist_ok=True)
    URLS_PATH.write_text("\n".join(sorted(urls)) + "\n", encoding="utf-8")


def _already_fetched_urls() -> set[str]:
    if not INDEX_PATH.exists():
        return set()
    out = set()
    for ln in INDEX_PATH.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            out.add(_canonicalize(json.loads(ln)["url"]))
        except Exception:
            continue
    return out


async def discover(page: Page, slug: str, idle_threshold: int, throttle: tuple[float, float]) -> set[str]:
    seen = _load_lines(URLS_PATH)
    if seen:
        print(f"Resuming discovery with {len(seen)} URLs already saved")
    idle = 0
    while idle < idle_threshold:
        urls: list[str] = await page.evaluate(
            """(slug) => {
              const re = new RegExp('/' + slug + '/(posts|videos|photos|permalink\\\\.php|story\\\\.php)(/|\\\\?)');
              return Array.from(document.querySelectorAll('a[href]'))
                .map(a => a.href)
                .filter(h => re.test(h));
            }""",
            slug,
        )
        new = 0
        for u in urls:
            c = _canonicalize(u)
            if c in seen:
                continue
            seen.add(c)
            new += 1
        prev_h = await page.evaluate("document.body.scrollHeight")
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(random.uniform(*throttle))
        new_h = await page.evaluate("document.body.scrollHeight")
        if new == 0 and new_h == prev_h:
            idle += 1
            print(f"  discover idle {idle}/{idle_threshold} (urls: {len(seen)})")
        else:
            if idle:
                print(f"  resumed; +{new} (urls: {len(seen)})")
            idle = 0
        _persist_urls(seen)
    return seen


# A FB permalink page renders multiple story_message divs (the main post + a
# "More from this Page" sidebar carousel). Both link back to the target pid
# and neither sits inside [role="article"], so structural heuristics tied to
# pid-anchor presence or article ancestry cannot discriminate.
#
# Reliable discriminator: document.title. FB sets the title from the actual
# permalinked post's text (truncated, suffixed " - <PageName> | Facebook").
# The sidebar carousel items DO NOT contribute to the title. So: pick the
# story_message whose innerText starts with the title's leading words.
# Fall back to the largest-by-innerText story_message if title matching fails
# (rare: emoji-only / image-only posts where title is the page name).
_FETCH_JS = """
(targetPid) => {
  const stories = Array.from(document.querySelectorAll('[data-ad-rendering-role="story_message"]'));
  if (stories.length === 0) {
    // Video / media posts: no story_message. Fall back to the longest
    // span[dir="auto"] that is NOT inside a comment [role="article"].
    // On watch pages, comments are usually not loaded, so any substantial
    // span is the description. Sort by innerText length; pick the longest.
    const spans = Array.from(document.querySelectorAll('span[dir="auto"]'))
      .filter(s => !s.closest('[role="article"]') && (s.innerText || '').trim().length > 30);
    if (spans.length === 0) return null;
    const best = spans.sort((a, b) =>
      (b.innerText || '').length - (a.innerText || '').length
    )[0];
    let container = best;
    let cn = best;
    for (let j = 0; j < 15 && cn.parentElement; j++) {
      cn = cn.parentElement;
      if (cn.querySelector('[role="article"]')) break;
      container = cn;
    }
    return container.outerHTML;
  }
  // Build a needle from the title: strip " - <PageName> | Facebook" suffix
  // and any trailing ellipsis; keep first ~25 chars as a search prefix.
  let title = document.title || '';
  title = title.replace(/\\s*-\\s+[^-|]+\\s+\\|\\s+Facebook\\s*$/, '').trim();
  // Strip leading non-letter chars (emojis, symbols, notification badges like
  // "(1) ") so they don't corrupt the needle used to match story_message text.
  const needle = title.replace(/[…\\.]{2,}$/, '').trim()
    .replace(/^[^\\p{L}]+/u, '').trim().slice(0, 25);
  let chosen = null;
  if (needle.length >= 6) {
    chosen = stories.find(sm => {
      const txt = (sm.innerText || '').replace(/\\s+/g, ' ').trim();
      return txt.startsWith(needle) || txt.includes(needle);
    }) || null;
  }
  if (!chosen) {
    // Fallback: largest story_message by visible text length.
    chosen = [...stories].sort((a, b) =>
      (b.innerText || '').length - (a.innerText || '').length
    )[0];
  }
  if (!chosen) return null;
  // Expand outward to capture {header + body + engagement row}; stop just
  // before any [role="article"] descendant enters the subtree (= comments).
  let container = chosen;
  let cn = chosen;
  for (let j = 0; j < 20 && cn.parentElement; j++) {
    cn = cn.parentElement;
    if (cn.querySelector('[role="article"]')) break;
    container = cn;
  }
  return container.outerHTML;
}
"""


async def fetch_one(page: Page, url: str, throttle: tuple[float, float]) -> str | None:
    post_id = _post_id_from_url(url) or ""
    if not post_id:
        return None
    # Video pages stream continuously and never reach networkidle; use
    # domcontentloaded for those and networkidle for regular posts.
    wait_until = "domcontentloaded" if "/videos/" in url else "networkidle"
    await page.goto(url, wait_until=wait_until, timeout=60000)
    try:
        await page.wait_for_function(
            "(pid) => location.href.includes(pid)",
            arg=post_id,
            timeout=10000,
        )
    except Exception:
        print(f"    redirect: landed at {page.url}")
        return None
    # Confirm the actual post DOM rendered, not just the shell — an anchor
    # whose href references this post's id must exist somewhere on the page.
    try:
        await page.wait_for_function(
            """(pid) => {
              return Array.from(document.querySelectorAll('a[href]'))
                .some(a => a.href.includes(pid));
            }""",
            arg=post_id,
            timeout=25000,
        )
    except Exception:
        pass
    await page.evaluate("window.scrollBy(0, 600)")
    try:
        await page.wait_for_selector(
            '[data-ad-rendering-role="story_message"]', timeout=15000
        )
    except Exception:
        pass  # image-only / video posts may have no story_message
    await asyncio.sleep(1)
    html: str | None = await page.evaluate(_FETCH_JS, post_id)
    if not html:
        await asyncio.sleep(random.uniform(*throttle))
    return html


async def fetch(page: Page, urls: set[str], throttle: tuple[float, float], limit: int | None = None) -> int:
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    done = _already_fetched_urls()
    todo = sorted(urls - done)
    if limit is not None:
        todo = todo[:limit]
    print(f"Already fetched: {len(done)}; remaining this run: {len(todo)}")
    written = 0
    errs = 0
    for i, url in enumerate(todo, 1):
        try:
            html = await fetch_one(page, url, throttle)
            if not html:
                print(f"  [{i}/{len(todo)}] no article on {url}")
                errs += 1
                continue
            post_id = _post_id_from_url(url) or f"unknown_{i}"
            (SNAP_DIR / f"{post_id}.html").write_text(html, encoding="utf-8")
            with INDEX_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(
                    {"post_id": post_id, "url": url, "scraped_at": time.time()},
                    ensure_ascii=False,
                ) + "\n")
            written += 1
            print(f"  [{i}/{len(todo)}] written={written} errs={errs} size={len(html)}")
        except Exception as e:
            errs += 1
            print(f"  [{i}/{len(todo)}] error on {url}: {type(e).__name__}: {e}")
            if errs >= 5 and errs > written:
                print("  too many errors; halting")
                break
    return written


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True, help="Facebook page slug or numeric ID")
    ap.add_argument("--idle", type=int, default=8, help="Stop discovery after N idle scrolls")
    ap.add_argument("--throttle-min", type=float, default=4.0)
    ap.add_argument("--throttle-max", type=float, default=8.0)
    ap.add_argument("--discover-only", action="store_true")
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--limit", type=int, default=None, help="Fetch at most N URLs this run (for testing)")
    args = ap.parse_args()

    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    if not AUTH_STATE.exists():
        print(f"ERROR: {AUTH_STATE} not found. Run scripts/login_once.py first.")
        sys.exit(1)

    throttle = (args.throttle_min, args.throttle_max)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(AUTH_STATE),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()

        urls: set[str]
        if args.fetch_only:
            urls = _load_lines(URLS_PATH)
            if not urls:
                print(f"ERROR: --fetch-only requires {URLS_PATH} to exist")
                sys.exit(1)
            print(f"Loaded {len(urls)} URLs from {URLS_PATH}")
        else:
            feed_url = f"https://www.facebook.com/{args.page}/"
            print(f"[discover] navigating {feed_url}")
            await page.goto(feed_url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(5)
            urls = await discover(page, args.page, args.idle, throttle)
            print(f"[discover] done. {len(urls)} unique post URLs")
            if args.discover_only:
                await browser.close()
                return

        print(f"[fetch] starting; {len(urls)} URLs total" + (f"; limit={args.limit}" if args.limit else ""))
        n = await fetch(page, urls, throttle, limit=args.limit)
        print(f"[fetch] done. wrote {n} new snapshots -> {SNAP_DIR}")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
