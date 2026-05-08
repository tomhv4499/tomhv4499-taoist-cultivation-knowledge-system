"""One-time interactive Facebook login. Saves auth state for the scraper to reuse."""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
AUTH_STATE = ROOT / "auth_state.json"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
        print("=" * 60)
        print("A Chromium window has opened.")
        print("1. Log into Facebook (a throwaway/secondary account is safer).")
        print("2. Complete any 2FA / captcha.")
        print("3. Once you see your news feed, return here.")
        print("=" * 60)
        input("Press Enter when fully logged in: ")
        await context.storage_state(path=str(AUTH_STATE))
        print(f"Saved auth state -> {AUTH_STATE}")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
