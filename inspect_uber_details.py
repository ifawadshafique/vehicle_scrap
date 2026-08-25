"""
Expand ONE make's <details> accordion on Uber's eligible-vehicles page
and print exactly what appears inside it.

This tells us whether:
    (a) the model/eligibility data is already in the page HTML (just
        hidden until the <details> is opened), or
    (b) opening it triggers a new network request to fetch the data.

Run:

    python inspect_uber_details.py
"""

import re

from playwright.sync_api import sync_playwright

URL = "https://www.uber.com/au/en/eligible-vehicles/?city=melbourne"
TARGET_MAKE = "Toyota"  # change this if you want to test a different make


def dismiss_cookie_banner(page):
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
                page.wait_for_timeout(500)
                return
        except Exception:
            continue


def run():
    requests_after_expand = []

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

        def handle_request(request):
            requests_after_expand.append(f"{request.method} {request.url}")

        print(f"Loading {URL} ...")
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        dismiss_cookie_banner(page)
        page.wait_for_timeout(2000)

        # Scroll to trigger any lazy-loaded content, then poll for
        # <summary> elements to actually appear instead of assuming a
        # fixed wait is long enough.
        for _ in range(15):
            page.mouse.wheel(0, 2000)
            page.wait_for_timeout(400)

        summaries = page.locator("summary")
        count = summaries.count()

        waited_ms = 0
        while count == 0 and waited_ms < 15000:
            page.wait_for_timeout(1000)
            waited_ms += 1000
            summaries = page.locator("summary")
            count = summaries.count()

        print(f"Found {count} <summary> elements (after scrolling/waiting).")

        target_index = None

        for i in range(count):
            try:
                text = summaries.nth(i).inner_text(timeout=1000).strip()
            except Exception:
                continue

            if text.lower() == TARGET_MAKE.lower():
                target_index = i
                print(f"Matched '{TARGET_MAKE}' at summary index {i}.")
                break

        if target_index is None:
            print(f"Could not find a summary matching {TARGET_MAKE!r}. Listing all summary text:")
            for i in range(count):
                try:
                    text = summaries.nth(i).inner_text(timeout=500).strip()
                except Exception:
                    text = "<error>"
                print(f"  [{i}] {text!r}")
            browser.close()
            return

        target_summary = summaries.nth(target_index)

        # Get the enclosing <details> element (parent of the summary).
        details_element = target_summary.locator("xpath=..")

        print()
        print("--- BEFORE expanding ---")
        try:
            before_text = details_element.inner_text(timeout=2000)
        except Exception as e:
            before_text = f"<error: {e}>"
        print(before_text[:1000])

        # Now start watching network requests, then click to expand.
        page.on("request", handle_request)

        print()
        print(f"Clicking summary to expand '{TARGET_MAKE}'...")
        target_summary.click(timeout=5000)
        page.wait_for_timeout(2000)

        print()
        print("--- AFTER expanding ---")
        try:
            after_text = details_element.inner_text(timeout=2000)
        except Exception as e:
            after_text = f"<error: {e}>"
        print(after_text[:3000])

        print()
        print("--- Full outerHTML of the <details> element (first 3000 chars) ---")
        try:
            html = details_element.evaluate("el => el.outerHTML")
            print(html[:3000])
        except Exception as e:
            print(f"<error: {e}>")

        print()
        print("--- Network requests fired in the 2s after clicking ---")
        if requests_after_expand:
            for req in requests_after_expand:
                print(f"  {req}")
        else:
            print("  (none)")

        browser.close()


if __name__ == "__main__":
    run()