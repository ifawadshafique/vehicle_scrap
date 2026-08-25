"""
Inspect the live structure of Uber's eligible-vehicles page.

This does NOT try to scrape vehicle data. It just opens the page, waits
for it to settle, scrolls it fully (in case content lazy-loads), and
then reports:

    - counts of candidate interactive elements for several possible
      selectors, so we can see which one actually matches real
      make/model rows now
    - the visible text of the page body (first few thousand characters)
    - a full HTML dump (page_dump.html) and a full-page screenshot
      (page_dump.png) for manual inspection

Run:

    python inspect_uber_page.py
"""

from playwright.sync_api import sync_playwright

URL = "https://www.uber.com/au/en/eligible-vehicles/?city=melbourne"

HTML_DUMP = "page_dump.html"
SCREENSHOT_DUMP = "page_dump.png"

CANDIDATE_SELECTORS = [
    "[role='button']",
    "button",
    "a",
    "[role='tab']",
    "[role='option']",
    "[role='listitem']",
    "li",
    "select",
    "[data-testid]",
    "[class*='vehicle' i]",
    "[class*='make' i]",
    "[class*='model' i]",
    "[class*='accordion' i]",
    "[class*='card' i]",
    "[class*='row' i]",
    "summary",
    "details",
]


def dismiss_cookie_banner(page):
    import re

    patterns = [
        re.compile(r"accept all", re.I),
        re.compile(r"accept cookies", re.I),
        re.compile(r"^accept$", re.I),
        re.compile(r"i agree", re.I),
        re.compile(r"got it", re.I),
    ]

    for pattern in patterns:
        try:
            button = page.get_by_role("button", name=pattern)
            if button.count():
                button.first.click(timeout=3000)
                print(f"Dismissed cookie/consent banner (matched: {pattern.pattern!r}).")
                page.wait_for_timeout(500)
                return
        except Exception:
            continue

    print("No cookie/consent banner matched (may not be present).")


def scroll_full_page(page):
    """
    Scroll to the bottom in steps, in case vehicle data is lazy-loaded
    as the user scrolls.
    """
    prev_height = 0

    for _ in range(15):
        page.mouse.wheel(0, 2000)
        page.wait_for_timeout(400)

        height = page.evaluate("document.body.scrollHeight")

        if height == prev_height:
            break

        prev_height = height


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            )
        )

        page = context.new_page()

        print(f"Loading {URL} ...")
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)

        print(f"Page title: {page.title()!r}")

        dismiss_cookie_banner(page)

        # Give client-side JS time to hydrate/render.
        page.wait_for_timeout(3000)

        print("Scrolling to trigger any lazy-loaded content...")
        scroll_full_page(page)
        page.wait_for_timeout(1000)

        print()
        print("=" * 70)
        print("CANDIDATE SELECTOR COUNTS")
        print("=" * 70)

        for selector in CANDIDATE_SELECTORS:
            try:
                count = page.locator(selector).count()
            except Exception as e:
                count = f"error: {e}"

            print(f"{selector:30s} -> {count}")

        print()
        print("=" * 70)
        print("FIRST 15 ELEMENTS MATCHING [role='button'] OR button (whichever has more)")
        print("=" * 70)

        role_button_count = page.locator("[role='button']").count()
        plain_button_count = page.locator("button").count()

        best_selector = "[role='button']" if role_button_count >= plain_button_count else "button"
        locator = page.locator(best_selector)
        preview_count = min(locator.count(), 15)

        for i in range(preview_count):
            try:
                text = locator.nth(i).inner_text(timeout=1000).strip().replace("\n", " | ")
            except Exception as e:
                text = f"<could not read: {e}>"
            print(f"  [{i}] {text[:100]!r}")

        print()
        print("=" * 70)
        print("VISIBLE BODY TEXT (first 3000 chars)")
        print("=" * 70)

        try:
            body_text = page.locator("body").inner_text(timeout=5000)
            print(body_text[:3000])
        except Exception as e:
            print(f"Could not read body text: {e}")

        # Save full HTML + screenshot for manual inspection.
        try:
            html = page.content()
            with open(HTML_DUMP, "w", encoding="utf-8") as f:
                f.write(html)
            print()
            print(f"Full HTML saved to: {HTML_DUMP}")
        except Exception as e:
            print(f"Could not save HTML: {e}")

        try:
            page.screenshot(path=SCREENSHOT_DUMP, full_page=True)
            print(f"Full-page screenshot saved to: {SCREENSHOT_DUMP}")
        except Exception as e:
            print(f"Could not save screenshot: {e}")

        browser.close()


if __name__ == "__main__":
    run()
