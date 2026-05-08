# Project Context Log — Posts-Extractor RAG

_Updated after each phase. Read this at the start of any new session before
touching code. Convention: append outcomes, never rewrite history._

---

## Project Overview

**Goal**: Fully-local RAG over **<1,000 Vietnamese spiritual posts** scraped from
a single third-party public Facebook page (2016 → present). Organize fragmented
posts into a comprehensive, queryable knowledge base. LLM answers in Vietnamese
with citations.

**Constraints (user-confirmed)**:
- Free / no recurring API cost
- Hardware-light (user cannot run local LLMs) → answer LLM is **Gemini 2.0 Flash** (free tier)
- Vietnamese-first
- Third-party page → must scrape (no Graph API access)

## Stack (final)

| Layer | Tool |
|---|---|
| Scraper | Playwright + persistent context on `m.facebook.com` |
| Parser | BeautifulSoup4 on saved HTML |
| Storage | JSONL + SQLite (FTS5) |
| OCR | pytesseract `-l vie` (image-only posts) |
| Embeddings | BAAI/bge-m3 (sentence-transformers, CPU) |
| Vector DB | ChromaDB (embedded) |
| Topics | BERTopic (UMAP + HDBSCAN) |
| Reranker | BAAI/bge-reranker-v2-m3 |
| Answer LLM | Gemini 2.0 Flash via `google-genai` SDK |

**Approved plan**: `C:\Users\zantu\.claude\plans\ultraplan-cannot-launch-remote-floating-ember.md`

---

## Phase 0 — Setup

**Status**: ✅ Complete (2026-04-25)

**Files written**:
- `requirements.txt` — pinned versions for playwright, BS4, sentence-transformers,
  chromadb, bertopic, google-genai, pytesseract, python-dotenv, etc.
- `.env.example` — template with `GEMINI_API_KEY=`
- `.env` — actual Gemini API key (gitignored)
- `.gitignore` — excludes `.env`, `auth_state.json`, `data/raw/snapshots/`,
  `data/clean/*.db`, `data/chroma/`, `data/topics/`, `.venv/`, `__pycache__/`

**Install commands** (user runs once):
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

**Gemini key**: obtained at <https://aistudio.google.com/apikey>; stored in `.env`
(gitignored). For Phase 1 the code reads via `python-dotenv` → `os.environ["GEMINI_API_KEY"]`.

**Awaiting**: user runs install, confirms `playwright install chromium` succeeds,
then says "proceed" → Phase 1.

---

## Phase 1 — Scraper

**Status**: ⚠️ first run captured comments not posts; scraper fixed; awaiting re-run (2026-04-25)

**Files written**:
- `scripts/login_once.py` — interactive headed Chromium → saves `auth_state.json`
- `src/scrape/fb_scraper.py` — loads auth state, scrolls page, snapshots `[role="article"]`
  outerHTML to `data/raw/snapshots/<post_id>.html`, appends index entry to `data/raw/index.jsonl`
- `src/scrape/parser.py` — BS4 parses snapshots → `data/raw/posts.jsonl` with
  `{post_id, url, timestamp, text, image_urls, hashtags}`
- `src/__init__.py`, `src/scrape/__init__.py` — package markers

**Design**:
- Snapshot-first: HTML saved before parsing → re-parsable when FB DOM drifts.
- Dedup by canonical post URL (`/posts/`, `/permalink.php`, `/story.php`, `/videos/`, `/photos/`).
- Throttle: 4–8s randomized between scrolls.
- Stop condition: N consecutive scrolls with zero new articles AND no scroll-height change.
- Year filtering deferred to ingest phase (cleaner: parse timestamps then filter).

**Run sequence** (user):
```
python scripts/login_once.py                          # one-time
python -m src.scrape.fb_scraper --page <slug>         # scrape
python -m src.scrape.parser                           # parse snapshots -> jsonl
```

**Verify**:
- `dir data\raw\snapshots\*.html` count matches captured posts
- `type data\raw\posts.jsonl` (Windows) — spot-check 5 entries against page in browser
- Date range of `timestamp` field spans 2016 → today

### First-run finding (2026-04-25, page=`vothuongnguyenthuy`)

Captured 33 articles, 0 timestamps, 0 images, all texts <300 chars and all URLs
contained `?comment_id=...`. Inspection of one snapshot: 0 `<time>` elements,
0 `<img>`, single nested article wrapper, link to a video with comment_id.
Conclusion: profile feed contains comment-activity articles ("X commented on Y")
that match `[role="article"]` and have a `/<slug>/videos/.../?comment_id=...`
link inside, which my original `_POST_LINK_RE` accepted.

**Fix applied** to `src/scrape/fb_scraper.py`:
- `_capture_articles` now does a single `page.evaluate` to fetch outerHTML of
  every TOP-LEVEL article (`!parentElement.closest('[role="article"]')`)
- New `_find_post_permalink(html, slug)` predicate requires:
  1. URL on `/<slug>/...` path
  2. URL matches `_POST_LINK_RE` AND has no `comment_id`
  3. Anchor carries an `aria-label` (post timestamps have it; comments don't)
- Validated: filter rejects all 33 prior comment-snapshots ✓

**Next**: clean stale data, re-run scraper.
```
rm -rf data/raw/snapshots/* data/raw/index.jsonl data/raw/posts.jsonl
python -m src.scrape.fb_scraper --page vothuongnguyenthuy --idle 8
python -m src.scrape.parser
```

### Second-run finding (2026-04-25, page=`vothuongnguyenthuy`)

Re-run captured **0 posts**. Diagnosis via `scripts/debug_dump.py`:
- Profile feed at `facebook.com/vothuongnguyenthuy/` returns only 6 top-level
  articles per page-load, ALL of them comment-activity wrappers (14-17 KB each,
  zero `<time>` / `<h2>`, contain only a visitor's reply + relative-time link).
- BUT: every wrapper carries an `<a href>` to the underlying post URL on
  `/<slug>/posts/<pfbid>?comment_id=...`.

This profile is one where the feed is *exclusively* activity items. Strict
post/comment filter correctly rejected all of them.

**Pivot to two-phase scraper** (`src/scrape/fb_scraper.py` rewritten):
1. **Discover** — scroll the feed, harvest every `<a href>` matching
   `/<slug>/(posts|videos|photos|permalink.php|story.php)/`, canonicalize
   (strip query), persist to `data/raw/post_urls.txt`. Resumable.
2. **Fetch** — for each URL, navigate, find the top-level article authored by
   `<slug>` (or fall back to the first top-level article), snapshot outerHTML,
   append to `data/raw/index.jsonl`. Resumable: skips URLs already in index.

CLI flags added: `--discover-only`, `--fetch-only`.

**Run sequence** (user, staged):
```
del D:\posts-extractor\data\raw\index.jsonl D:\posts-extractor\data\raw\post_urls.txt D:\posts-extractor\data\raw\snapshots\*.html
python -m src.scrape.fb_scraper --page vothuongnguyenthuy --discover-only --idle 10
# verify post_urls.txt has reasonable count, then:
python -m src.scrape.fb_scraper --page vothuongnguyenthuy --fetch-only
python -m src.scrape.parser
```

### Third-run finding (2026-04-25, page=`vothuongnguyenthuy`)

Discovery: 760 URLs harvested before user halted (good — proves discovery works).
Fetch (5 URLs sampled): 3 snapshots with 50–334 char comment-style text, 2 empty
(2.4 KB each). 0 timestamps parsed.

**Root causes**:
1. `_FETCH_JS` selected the *first* top-level article whose author is `/<slug>` —
   on a post-detail page, comments by the page owner ALSO match that predicate.
   Need size-based selection: posts are 10–50 KB, comments 1–5 KB. Largest
   top-level article wins.
2. `wait_until="domcontentloaded"` fires before the post body lazy-loads. Need
   `wait_for_selector('[role="article"]')` + a small scroll to trigger render.
3. Modern FB uses anchor `aria-label` (e.g. "5 tháng 5, 2024 lúc 7:32") for post
   timestamps, not `<time>` tags. Parser missed all of them.

**Fixes applied**:
- `fb_scraper.py` `_FETCH_JS` → sort top-level articles by `outerHTML.length` desc, return largest.
- `fb_scraper.py` `fetch_one` → `await page.wait_for_selector('[role="article"]', timeout=15000)`, then `scrollBy(0,600)`.
- `fb_scraper.py` → added `--limit N` for staged verification.
- `parser.py` `_extract_timestamp` → falls back to first anchor `aria-label` matching a date regex (handles VN months, relative times, "20xx" years).

**Next staged run**:
```
del D:\posts-extractor\data\raw\index.jsonl D:\posts-extractor\data\raw\snapshots\*.html
python -m src.scrape.fb_scraper --page vothuongnguyenthuy --fetch-only --limit 5
python -m src.scrape.parser
```
Expect: 5 snapshots > 30 KB each, parsed text > 200 chars per post, timestamps populated.

### Fourth-run finding (2026-04-26, page=`vothuongnguyenthuy`)

5 snapshots written, sized 19-28 KB. **Still comments**: parsed texts 27-280
chars (e.g. "Fan cứng hả daddy", "100 điểm cho quyển lịch:3"), 0 timestamps,
0 `<time>` tags, 0 `<h2>`, 0 `data-ad-rendering-role="story_message"`. The
"largest top-level article" rule is wrong on permalink pages — comment threads
with many replies/GIFs can outgrow the post body.

**Fix applied** to `src/scrape/fb_scraper.py`:
- `_FETCH_JS` → require the picked article to **contain** a
  `[data-ad-rendering-role="story_message"]` descendant. That selector is
  unique to post bodies; comments never carry it.
- `fetch_one` → `wait_for_selector('[data-ad-rendering-role="story_message"]', timeout=20000)`
  before snapshotting. If it never appears (rare image-only posts), fall back
  to largest top-level article.
- Added `scripts/debug_permalink.py` to dump full body + every top-level
  article from a single permalink for inspection.

**Next staged run** (clean + retry):
```
del D:\posts-extractor\data\raw\index.jsonl
del D:\posts-extractor\data\raw\snapshots\*.html
python -m src.scrape.fb_scraper --page vothuongnguyenthuy --fetch-only --limit 5
python -m src.scrape.parser
```
If still bad: `python scripts/debug_permalink.py --url <one URL from post_urls.txt>`
and inspect `data/raw/debug_permalink/full_body.html`.

### Fifth-run finding (2026-04-26)

Debug-permalink dump on a real post URL revealed: `story_message` exists on
the page (count=2: post body + a quoted card), but **none of the 18 top-level
`[role="article"]` elements contained `story_message`** — they're all comments.
The post body lives OUTSIDE any article element on this page variant. The
"require story_message inside top-level article" filter rejected everything.

**Fix applied** (`src/scrape/fb_scraper.py` `_FETCH_JS`):
- Stop anchoring on `[role="article"]` entirely.
- Anchor on first `[data-ad-rendering-role="story_message"]` (the post body).
- Walk up ancestors (≤25 hops) until finding one that also contains an `<a>` with
  `aria-label` matching a date pattern (timestamp). That bounds the snapshot
  to `{header + body + engagement row}` and excludes comments (which are
  separate sibling subtrees).
- Fallback to largest top-level article only when `story_message` is absent
  (rare: image-only or shared-link card variants).

### Sixth-run finding (2026-04-26)

5 URLs fetched → 5 byte-identical 1402-byte snapshots, all containing the
same heading "Mũ nào ngã cũng đau hết các bác ah…". Diagnosis: FB intercepts
sequential `page.goto()` to same-origin URLs as SPA navigation, so the previous
post's `story_message` element persisted in the DOM and `wait_for_selector`
returned instantly against stale content.

**Fix applied** (`src/scrape/fb_scraper.py` `fetch_one`):
- Navigate to `about:blank` BEFORE each post URL — flushes the DOM.
- After `goto(url)`, `wait_for_function` until `location.href.includes(post_id)`
  — guards against FB silently redirecting an unknown pfbid back to the page feed.

### Seventh-run finding (2026-04-26)

Tested with one verified-Buddhist URL (`pfbid02LRpZm…` — user confirmed via
screenshot the post is "TẾT HÀN THỰC MÙNG 3-THÁNG 3 ÂM LỊCH"). Capture returned
3 KB of unrelated content: "Khánh Hòa đặt mục tiêu nâng 7 xã trọng điểm thành
phường" (a 2026-04-25 government news post, truncated with "Xem thêm"). Diagnosis:
permalink pages render MULTIPLE `story_message` divs (main post + sidebar/feed
previews), and FB hydrates the sidebar first. `stories[0]` was the sidebar
preview of the page's latest post.

Also found that 5 of 5 first-batch URLs were `pfbid01…` prefix, which appear to
be activity/comment aliases (not the page's posts). Of 760 discovered URLs,
360 are `pfbid02…` (real posts), 5 are `pfbid01…`, ~395 other prefixes — need
to check those.

**Fix applied** (`src/scrape/fb_scraper.py`):
- `_FETCH_JS` rewritten to take a `targetPid` argument. Find anchor with
  `href.includes(targetPid)` AND `aria-label` (post header timestamp link),
  walk up to find enclosing story_message, expand to the largest ancestor that
  excludes `[role="article"]` (comments).
- `fetch_one` now waits for that target-pid anchor to render (timeout 25s)
  rather than waiting for any story_message.
- `URLS_PATH` was overwritten by `echo >` (UTF-16 BOM) during a manual test —
  user lost the 760 discovered URLs. Need to re-run discovery.

### Eighth-run finding (2026-04-26) — capture verified ✅

`debug_capture.py` proved the pfbid-anchor walk was inadequate: BOTH the real
TẾT HÀN THỰC story_message AND the "More from this Page" pocket-square sidebar
had `pid_ancestor_distance=2` for the target pid. Discriminator that worked:
**`document.title`** ("TẾT HÀN THỰC MÙNG 3- THÁNG 3 ÂM LỊCH … - Điêu Khắc Vận
Mệnh | Facebook") — sidebar items don't contribute to the title.

`_FETCH_JS` rewritten: strip `" - <PageName> | Facebook"` suffix from
`document.title`, take first 25 chars as needle, pick the story_message whose
innerText starts-with / contains that needle (fallback: largest by innerText).

User confirmed parsed content is now correct. Phase 1 unblocked.

Discovery re-run yielded **1681 URLs**. All 1681 fetched successfully.

**Final fixes applied**:
- `wait_until="domcontentloaded"` for `/videos/` URLs (watch pages stream
  indefinitely, never reach networkidle)
- `_FETCH_JS` fallback for `stories.length === 0`: find longest `span[dir="auto"]`
  not inside `[role="article"]` — captures video description text
- Needle strip regex changed to `[^\p{L}]+` (was `[^\p{L}\p{N}]+`) so
  notification badges `(1) ` and emojis are both stripped before matching
- `wait_for_selector` for story_message increased from 8s → 15s for slow posts

**Phase 1 status**: ✅ Complete (2026-04-27). 1681 snapshots in
`data/raw/snapshots/`, 1681 entries in `data/raw/index.jsonl`.

---
