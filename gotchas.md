# Gotchas — Posts-Extractor RAG

_Mistakes converted into rules. Review at session start._

---

## 2026-04-25

### Empty journal files at session start = intentional reset
**Rule**: When `context-log.md` and/or `gotchas.md` exist as **0-byte** files at the
start of a session, treat them as a fresh-start signal from the user — do not
search for prior content or assume the file was corrupted. Read once to confirm
size, then write a fresh project header.
**Why**: Wasted a tool call re-reading after the file was wiped between writes.

### A FB permalink page renders MULTIPLE story_message divs — disambiguate via document.title
**Rule**: Don't pick by `stories[0]`, document order, size, OR pfbid-anchor
walk. A permalink page renders the target post body PLUS sidebar previews
("More from this Page", related carousel) — each with its own
`[data-ad-rendering-role="story_message"]` AND each containing anchors whose
`href` includes the same target pfbid. So pfbid-ancestor walks pick *any* of
them; size picks the longest sidebar item. The reliable discriminator is
**`document.title`**: FB sets it from the actual permalinked post's text
(truncated, suffixed `" - <PageName> | Facebook"`). Sidebar carousel items
DO NOT contribute to the title. Strip the suffix, take the first ~25 chars
as a needle, and pick the story_message whose `innerText` starts with /
contains that needle. Fallback to largest-by-innerText only when title
matching fails (rare: emoji-only / image-only posts where title is just the
page name). Then expand outward, stopping just before any `[role="article"]`
descendant enters the subtree (= comments).
**Why**: debug_capture.py confirmed two story_messages, both with
`pid_ancestor_distance=2`; only `document.title` distinguished sidebar from
the real post. Captured 3 KB of "Khánh Hòa news" sidebar previously at a URL
whose actual content was a Tết Hàn Thực Buddhist post.

### Sequential `page.goto()` on FB is SPA navigation, not a hard reload
**Rule**: Between fetches of different FB post URLs, navigate to `about:blank`
first. FB's React app intercepts same-origin `page.goto()` as in-app navigation;
the previous post's DOM (including `[data-ad-rendering-role="story_message"]`)
stays in place, and `wait_for_selector` returns immediately against stale
content. Also verify `location.href.includes(post_id)` after goto — FB
silently redirects unknown pfbids back to the page feed.
**Why**: Captured 5 byte-identical 1402-byte snapshots in a row — every URL
returned the same first post's heading because the DOM was never replaced.

### On some FB pages, the post body lives OUTSIDE any `[role="article"]`
**Rule**: Don't anchor post capture on `[role="article"]` at all. On
`vothuongnguyenthuy` (and likely many other personal-account pages), the post
body is in plain `<div>`s; ALL `[role="article"]` elements on a permalink page
are comments. Anchor on `[data-ad-rendering-role="story_message"]` instead, then
walk up ancestors to find the smallest container that also includes a timestamp
anchor (anchor with `aria-label` matching a date). That gives header + body
+ engagement row without comments.
**Why**: Diagnostic on one permalink showed `story_message_count=2` (post body
+ a quoted card) and 18 top-level `[role="article"]` elements, **none** of
which contained `story_message`. Capturing any article gave us comments.

### On a post-detail page, "largest top-level article" is NOT reliably the post
**Rule**: Don't pick the post by `outerHTML.length`. On a permalink page, comments
with many replies/stickers can render as top-level `[role="article"]` elements
larger than the post itself. The reliable signal is **`data-ad-rendering-role="story_message"`**
— only post bodies have that div. Pick the top-level article that **contains** a
`story_message` descendant. If none has one, the page hasn't fully loaded yet —
wait/scroll more.
**Why**: After switching to "largest top-level article" we still captured 27-280
char comment text on 5 sampled URLs (e.g. "Fan cứng hả daddy") with no `<time>`,
no `<h2>`, no `story_message`. The largest top-level article on those permalink
pages was a comment thread, not the post.

### Facebook lazy-loads post body AFTER `domcontentloaded`
**Rule**: `page.goto(url, wait_until="domcontentloaded")` fires before the post
content renders. Always follow with `page.wait_for_selector('[role="article"]', timeout=15000)`
and a `scrollBy(0, 600)` to trigger lazy-loaded media + comments.
**Why**: First fetch round captured 2.4 KB "empty" snapshots because the article
shell rendered but body was still loading when we evaluated outerHTML.

### Modern FB uses anchor `aria-label` for post timestamps, not `<time>` tags
**Rule**: For timestamp extraction, fall back to scanning anchors for
`aria-label` matching date patterns (VN: "tháng N", "X giờ trước"; EN: "Month
DD, YYYY"; year `20\d{2}`). The `<time>` tag is no longer present on most posts.
**Why**: First parse pass found 0 timestamps in 33 snapshots; FB DOM has
moved away from semantic `<time>` to aria-label-on-anchor.

### Personal Facebook profile feeds may contain ZERO own-posts; only activity wrappers
**Rule**: When scraping a personal profile (not a Page), `https://facebook.com/<slug>/`
may render only "X commented on Y's post" activity wrappers — NOT the user's own
posts. The activity wrappers contain only the visitor's comment text + a label
(author name) + a "11 tuần"-style relative-time link to the underlying post.
**Implication**: The profile feed is sufficient for **URL discovery** (every
activity wrapper references a real post URL on the slug's path) but NOT for
content capture. Switch to two-phase:
1. Phase A: scroll feed, collect all `<a href>` matching `/<slug>/(posts|videos|photos|permalink.php|story.php)/...`, canonicalize (drop query string) → URL list.
2. Phase B: navigate to each URL directly, capture the top-level article whose author link is `/<slug>`.
**Why**: Confirmed by inspecting `vothuongnguyenthuy` profile feed — 6 of 6
top-level articles were 14-17KB activity wrappers containing only a comment
(50-char Vietnamese reply) + author label + relative-time link. Zero `<time>`
tags, zero `<h2>` headings, zero post body content.

### Facebook `[role="article"]` matches comments too, not just posts
**Rule**: Querying `[role="article"]` on a Facebook profile feed returns BOTH
top-level posts AND standalone comment-activity articles (e.g. "X commented on
Y's video") AND nested comment articles. To capture *only the user's own posts*:
1. The article must contain a permalink anchor whose `href` matches the target
   slug path (`/<slug>/posts/`, `/videos/`, `/photos/`, etc.) **without**
   `comment_id` query.
2. That permalink anchor must carry an `aria-label` (post timestamps have it;
   comment timestamp text doesn't).
3. The URL slug-path filter rules out other people's posts that show up in a
   profile feed via "X is now friends with Y" style activity items.
**Why**: First scrape of `vothuongnguyenthuy` page captured 33 comment articles,
zero actual posts; all parsed records had no timestamp, no images, short reply-
style text averaging 125 chars. Confirmed by inspecting raw snapshot HTML
(0 `<time>` elements, 0 `<img>`, single nested article wrapper).

### `.env.example` is a committed template; `.env` is the runtime config
**Rule**: When the user supplies a real secret value, it goes in `.env` (gitignored).
`.env.example` should hold only an empty `KEY=` placeholder so it stays safe to
commit. If the user pastes a real key into `.env.example`, propagate it to `.env`
so loaders find it, and leave `.env.example` alone unless asked.
**Why**: `python-dotenv` and most loaders read `.env` by default — not `.env.example`.
A key in `.env.example` is both a leak risk and a non-functional location.
