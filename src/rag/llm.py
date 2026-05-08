"""Anthropic Claude wrapper with streaming. SDK handles 429/overload retries."""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_client = None

FAST_MODEL = "claude-haiku-4-5"   # map phase: cheap, fast extraction
BIG_MODEL = "claude-opus-4-7"     # reduce phase: quality synthesis


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            max_retries=4,
        )
    return _client


def generate(prompt: str, model: str = BIG_MODEL) -> str:
    client = _get_client()
    with client.messages.stream(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)
        print()
        return stream.get_final_message().content[0].text
