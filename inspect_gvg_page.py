"""
Inspect the live structure of the Green Vehicle Guide search page.

This does NOT try to look up a real vehicle. It opens the search page,
waits for it to settle, and reports:

    - counts of <select> elements and a preview of each one's first
      several options (to see if make/model are still plain <select>
      dropdowns, or something else now -- a searchable combobox,
      buttons, etc.)
    - counts of other candidate interactive elements
    - the visible text of the page body (first few thousand characters)
    - a full HTML dump (gvg_dump.html) and screenshot (gvg_dump.png)

Run:

    python inspect_gvg_page.py
"""

from playwright.sync_api import sync_playwright

URL = "https://greenvehicleguide.gov.au/Vehicle/Search"

HTML_DUMP = "gvg_dump.html"
SCREENSHOT_DUMP = "gvg_dump.png"

CANDIDATE_SELECTORS = [
    "select",
    "[role='combobox']",
    "[role='listbox']",
    "[role='button']",
    "button",
    "input",
    "a",
    "[data-testid]",
    "[class*='make' i]",
    "[class*='model' i]",
    "[class*='search' i]",
    "[class*='dropdown' i]",
    "[class*='autocomplete' i]",
]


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
        page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        print(f"Page title: {page.title()!r}")

        page.wait_for_timeout(3000)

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

        select_count = page.locator("select").count()

        print()
        print("=" * 70)
        print(f"ALL <select> ELEMENTS ({select_count} found) -- first 8 options each")
        print("=" * 70)

        for i in range(select_count):
            select = page.locator("select").nth(i)

            try:
                select_id = select.get_attribute("id") or ""
                select_name = select.get_attribute("name") or ""
            except Exception:
                select_id = select_name = "<error>"

            print(f"\nselect[{i}]  id={select_id!r}  name={select_name!r}")

            try:
                options = select.locator("option").evaluate_all(
                    "opts => opts.slice(0, 8).map(o => (o.textContent || '').trim())"
                )
                for text in options:
                    print(f"    - {text!r}")
            except Exception as e:
                print(f"    <error reading options: {e}>")

        print()
        print("=" * 70)
        print("VISIBLE BODY TEXT (first 3000 chars)")
        print("=" * 70)

        try:
            body_text = page.locator("body").inner_text(timeout=5000)
            print(body_text[:3000])
        except Exception as e:
            print(f"Could not read body text: {e}")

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
