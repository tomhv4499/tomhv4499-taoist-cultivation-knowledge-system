"""Export all posts to Obsidian markdown files.

Output: D:/daogia-rag/raw/YYYY-MM-DD <first line>.md
Each file has YAML frontmatter, full post body, and image URLs as plain links.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSONL = ROOT / "data" / "clean" / "posts_normalized.jsonl"
VAULT = Path("D:/daogia-rag/raw")

INVALID_CHARS = re.compile(r'[\\/:*?"<>|]')
MAX_TITLE_LEN = 80


def slugify(text: str) -> str:
    text = INVALID_CHARS.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_TITLE_LEN]


def first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line
    return "untitled"


def make_filename(date: str, text: str) -> str:
    prefix = date or "0000-00-00"
    title = slugify(first_line(text))
    return f"{prefix} {title}.md" if title else f"{prefix}.md"


def render(post: dict) -> str:
    date = post.get("date") or ""
    url = post.get("url") or ""
    hashtags = post.get("hashtags") or []
    text = post.get("text") or ""
    image_urls: list[str] = post.get("image_urls") or []

    # YAML frontmatter
    tag_str = ""
    if hashtags:
        tags = [f'  - "{t.lstrip("#")}"' for t in hashtags]
        tag_str = "tags:\n" + "\n".join(tags) + "\n"

    frontmatter = f"---\ndate: {date}\nurl: {url}\n{tag_str}---\n"

    # Body
    body = text.strip()

    # Images
    image_section = ""
    if image_urls:
        links = "\n".join(image_urls)
        image_section = f"\n\n## Hình ảnh\n\n{links}"

    return frontmatter + "\n" + body + image_section + "\n"


def main() -> None:
    if not JSONL.exists():
        sys.exit(f"JSONL not found: {JSONL}")

    VAULT.mkdir(parents=True, exist_ok=True)

    posts = []
    with JSONL.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                posts.append(json.loads(line))

    print(f"Exporting {len(posts)} posts to {VAULT} …")

    # Track used filenames to avoid collisions
    used: dict[str, int] = {}
    written = 0

    for post in posts:
        text = post.get("text") or ""
        date = post.get("date") or "0000-00-00"
        name = make_filename(date, text)

        # Deduplicate
        if name in used:
            used[name] += 1
            stem = name[:-3]
            name = f"{stem} ({used[name]}).md"
        else:
            used[name] = 0

        (VAULT / name).write_text(render(post), encoding="utf-8")
        written += 1

    print(f"Done — {written} files written to {VAULT}")


if __name__ == "__main__":
    main()
