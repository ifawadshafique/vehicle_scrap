"""
Scrape Uber's eligible-vehicles page for Melbourne using Playwright.

UPDATED APPROACH (Uber redesigned this page)
----------------------------------------------
Uber used to render this page's data via an API call
(getEligibleVehiclesForCity) that this script captured over the
network. That endpoint is no longer called by the page.

The page now renders every make as a native HTML <details>/<summary>
accordion, e.g.:

    <details>
      <summary>Toyota</summary>
      <div>
        <ul>
          <li><b>Alphard</b> - 2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)</li>
          ...
        </ul>
      </div>
    </details>

Crucially, this content is already present in the page's HTML the
moment it loads -- clicking a <summary> only toggles the browser's
native show/hide for <details>, it does not fetch anything. That means
we don't need to click anything or watch the network at all: we can
just read el.textContent out of the DOM for every make in one pass,
which is both faster and far more reliable than 68 separate clicks.

The script:

1. Opens Uber's eligible-vehicles page in a real Chromium browser.
2. Reads every make's <details> accordion directly from the DOM.
3. Parses each "<Model> - <eligibility>" line into make/model/eligibility.
4. Loads the previously saved JSON file.
5. Compares the new vehicle data against the previous data, ignoring
   meaningless ordering differences (UberX/UberXL order, category
   order within a year, dictionary key order, etc.) and reporting only
   real changes: new/removed vehicles, new/removed eligibility years,
   added/removed Uber categories.
6. Overwrites the previous JSON file with the new scrape -- unless
   this run captured nothing but a previous good scrape exists, in
   which case it refuses to overwrite (see bottom of run()).

Only ONE JSON file is maintained:

    uber_vehicle_runs/uber_eligible_vehicles_melbourne.json

Its shape is now a flat two-level map:

    {
        "scraped_at": "...",
        "by_make": {
            "Toyota": {
                "Alphard": "2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)",
                "Camry": "2011 (UberX) / 2019 (Comfort)",
                ...
            },
            ...
        }
    }

Install:

    pip install playwright
    playwright install chromium

Run:

    python scrape_uber_vehicles.py
"""

import json
import os
import re
from datetime import datetime

from playwright.sync_api import sync_playwright


# ============================================================================
# SETTINGS
# ============================================================================

URL = "https://www.uber.com/au/en/eligible-vehicles/?city=melbourne"

ARCHIVE_DIR = "uber_vehicle_runs"

DATA_FILE = os.path.join(
    ARCHIVE_DIR,
    "uber_eligible_vehicles_melbourne.json"
)

DEBUG_SCREENSHOT = "debug_screenshot.png"

# How long (ms) to poll/wait for <summary> elements to appear after
# scrolling, before giving up.
SUMMARY_WAIT_TIMEOUT_MS = 15_000

COOKIE_BUTTON_PATTERNS = [
    re.compile(r"accept all", re.I),
    re.compile(r"accept cookies", re.I),
    re.compile(r"^accept$", re.I),
    re.compile(r"i agree", re.I),
    re.compile(r"got it", re.I),
]

# Splits "Alphard - 2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)"
# into ("Alphard", "2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)").
# Uses " - " (space-hyphen-space) as the delimiter so hyphenated model
# names like "C-HR" (no surrounding spaces) are left intact.
MODEL_LINE_PATTERN = re.compile(r"^(.*?)\s+-\s+(.+)$")


# ============================================================================
# COOKIE / CONSENT BANNER HANDLING
# ============================================================================

def dismiss_cookie_banner(page):
    """
    Best-effort attempt to click through a cookie-consent banner.
    """
    for pattern in COOKIE_BUTTON_PATTERNS:
        try:
            button = page.get_by_role("button", name=pattern)
            if button.count():
                button.first.click(timeout=3000)
                print(f"Dismissed cookie/consent banner (matched: {pattern.pattern!r}).")
                page.wait_for_timeout(500)
                return True
        except Exception:
            continue

    return False


# ============================================================================
# ELIGIBILITY STRING PARSER (unchanged)
# ============================================================================

def parse_eligibility_string(value):
    if not isinstance(value, str):
        return None

    result = {}
    sections = value.split(" / ")

    for section in sections:
        match = re.fullmatch(r"\s*(\d{4})\s*\((.*?)\)\s*", section)

        if not match:
            return None

        year = match.group(1)
        categories = {
            category.strip()
            for category in match.group(2).split(",")
            if category.strip()
        }
        result[year] = categories

    return result


# ============================================================================
# COMPARE ELIGIBILITY STRINGS (unchanged)
# ============================================================================

def diff_eligibility_strings(old, new, path):
    old_parsed = parse_eligibility_string(old)
    new_parsed = parse_eligibility_string(new)

    if old_parsed is None or new_parsed is None:
        return None

    changes = []
    old_years = set(old_parsed)
    new_years = set(new_parsed)

    for year in sorted(new_years - old_years):
        categories = ", ".join(sorted(new_parsed[year]))
        changes.append(f"+ ELIGIBILITY YEAR  {path} [{year}]: {categories}")

    for year in sorted(old_years - new_years):
        categories = ", ".join(sorted(old_parsed[year]))
        changes.append(f"- ELIGIBILITY YEAR  {path} [{year}]: {categories}")

    for year in sorted(old_years & new_years):
        old_categories = old_parsed[year]
        new_categories = new_parsed[year]

        for category in sorted(new_categories - old_categories):
            changes.append(f"+ CATEGORY          {path} [{year}]: {category}")

        for category in sorted(old_categories - new_categories):
            changes.append(f"- CATEGORY          {path} [{year}]: {category}")

    return changes


# ============================================================================
# JSON DIFF (unchanged -- already expects a flat {make: {model: str}} map)
# ============================================================================

def diff_json(old, new, path=""):
    changes = []

    if isinstance(old, dict) and isinstance(new, dict):
        old_keys = set(old.keys())
        new_keys = set(new.keys())

        for key in sorted(new_keys - old_keys, key=str):
            new_path = f"{path}.{key}" if path else str(key)
            changes.append(f"+ ADDED             {new_path} = {new[key]!r}")

        for key in sorted(old_keys - new_keys, key=str):
            old_path = f"{path}.{key}" if path else str(key)
            changes.append(f"- REMOVED           {old_path} (was {old[key]!r})")

        for key in sorted(old_keys & new_keys, key=str):
            new_path = f"{path}.{key}" if path else str(key)
            changes.extend(diff_json(old[key], new[key], new_path))

    elif isinstance(old, list) and isinstance(new, list):
        if old == new:
            return changes
        if len(old) != len(new):
            changes.append(f"~ CHANGED           {path}: list length {len(old)} -> {len(new)}")
        else:
            for i, (old_item, new_item) in enumerate(zip(old, new)):
                changes.extend(diff_json(old_item, new_item, f"{path}[{i}]"))

    else:
        if old != new:
            if isinstance(old, str) and isinstance(new, str):
                eligibility_changes = diff_eligibility_strings(old, new, path)

                if eligibility_changes is not None:
                    changes.extend(eligibility_changes)
                    return changes

            changes.append(f"~ CHANGED           {path}: {old!r} -> {new!r}")

    return changes


# ============================================================================
# LOAD / SAVE JSON
# ============================================================================

def load_previous_run(filepath):
    if not os.path.isfile(filepath):
        return None

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print()
        print("WARNING: Could not read previous file:")
        print(filepath)
        print(f"Reason: {e}")
        print("Comparison will be skipped.")
        return None


def save_current_run(data, filepath):
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# ============================================================================
# DOM EXTRACTION
# ============================================================================

def extract_all_makes(page):
    """
    Read every make's <details> accordion directly out of the DOM and
    return a list of {"make": str, "items": [str, ...]} dicts, one per
    make, where each item is the raw "<Model> - <eligibility>" text.

    Uses el.textContent (not innerText/inner_text) inside the browser
    so hidden/collapsed <details> content is still read correctly --
    textContent doesn't care about CSS visibility, only innerText does.
    """
    return page.evaluate(
        """
        () => {
            const results = [];
            const detailsEls = document.querySelectorAll('details');

            detailsEls.forEach(details => {
                const summary = details.querySelector('summary');
                let make = summary ? summary.textContent.trim() : null;
                if (make) make = make.replace(/\s*(Down|Up|▼|▲|🔽|🔼)$/i, '').trim();

                if (!make) return;

                const items = Array.from(details.querySelectorAll('li'))
                    .map(li => li.textContent.replace(/\\u00a0/g, ' ').trim())
                    .filter(text => text.length > 0);

                results.push({ make, items });
            });

            return results;
        }
        """
    )


def parse_model_line(line):
    """
    Parse "Alphard - 2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)"
    into ("Alphard", "2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)").

    Returns (None, None) if the line doesn't match the expected shape.
    """
    match = MODEL_LINE_PATTERN.match(line)

    if not match:
        return None, None

    model = match.group(1).strip()
    eligibility = match.group(2).strip()

    return model, eligibility


# ============================================================================
# MAIN SCRAPER
# ============================================================================

def run():

    captured = {}
    unparsed_lines = []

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

        print()
        print(f"Loading {URL} ...")
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        print(f"Page title: {page.title()!r}")

        dismiss_cookie_banner(page)
        page.wait_for_timeout(2000)

        # Scroll to trigger any lazy-loaded content, then poll for
        # <summary> elements to actually appear rather than assuming a
        # fixed wait is long enough.
        for _ in range(15):
            page.mouse.wheel(0, 2000)
            page.wait_for_timeout(400)

        summary_count = page.locator("summary").count()
        waited_ms = 0

        while summary_count == 0 and waited_ms < SUMMARY_WAIT_TIMEOUT_MS:
            page.wait_for_timeout(1000)
            waited_ms += 1000
            summary_count = page.locator("summary").count()

        print(f"Found {summary_count} make accordions.")

        if summary_count == 0:
            try:
                page.screenshot(path=DEBUG_SCREENSHOT, full_page=True)
                print(f"No accordions found. Saved a screenshot for inspection: {DEBUG_SCREENSHOT}")
            except Exception as e:
                print(f"No accordions found, and screenshot failed too: {e}")

        else:
            makes = extract_all_makes(page)

            for entry in makes:
                make = entry["make"]
                items = entry["items"]

                if not items:
                    continue

                models = {}

                for line in items:
                    model, eligibility = parse_model_line(line)

                    if model is None:
                        unparsed_lines.append(f"{make}: {line!r}")
                        continue

                    models[model] = eligibility

                if models:
                    captured[make] = models

        browser.close()

    total_models = sum(len(models) for models in captured.values())
    print(f"Parsed {len(captured)} makes, {total_models} models total.")

    if unparsed_lines:
        print(f"\nWARNING: {len(unparsed_lines)} line(s) didn't match the expected "
              f"'<Model> - <eligibility>' pattern and were skipped:")
        for line in unparsed_lines[:20]:
            print(f"    {line}")
        if len(unparsed_lines) > 20:
            print(f"    ... and {len(unparsed_lines) - 20} more")

    # ======================================================================
    # BUILD NEW DATA
    # ======================================================================

    new_data = {
        "scraped_at": datetime.now().isoformat(),
        "by_make": captured,
    }

    # ======================================================================
    # LOAD OLD DATA BEFORE OVERWRITING
    # ======================================================================

    previous_data = load_previous_run(DATA_FILE)

    # ======================================================================
    # COMPARE OLD VS NEW
    # ======================================================================

    print()
    print("=" * 75)

    if previous_data is None:
        print("No previous JSON file found.")
        print("This scrape will become the baseline for future comparisons.")
    else:
        print("Comparing new scrape against:")
        print(DATA_FILE)
        print()

        changes = diff_json(
            previous_data.get("by_make", {}),
            new_data.get("by_make", {}),
            path="by_make",
        )

        if not changes:
            print("\u2705 No substantive vehicle eligibility changes detected since the last run.")
            print()
            print("Ignored automatically:")
            print("  \u2022 UberX / UberXL ordering")
            print("  \u2022 Comfort / Comfort Electric ordering")
            print("  \u2022 Electric / UberX / UberXL ordering")
            print("  \u2022 Uber Max ordering")
            print("  \u2022 Black / Black Intercity ordering")
            print("  \u2022 JSON dictionary ordering")
            print("  \u2022 scraped_at timestamp")
        else:
            print(f"\U0001f6a8 {len(changes)} substantive change(s) detected:")
            print()
            for change in changes:
                print(change)

    print("=" * 75)

    # ======================================================================
    # OVERWRITE OLD JSON WITH NEW JSON
    #
    # Safety net: if this run captured nothing but a previous good
    # scrape exists, don't overwrite it -- a temporary scraping failure
    # shouldn't be able to wipe out good data. Delete the file yourself
    # if you really want to reset.
    # ======================================================================

    if not captured and previous_data and previous_data.get("by_make"):
        print()
        print("REFUSING to overwrite existing JSON: this run captured zero vehicles,")
        print("but the existing file already has data. Leaving the file untouched.")
        return

    # ----------------------------------------------------------------------
    # PRESERVE ENRICHMENT DATA (fueleco)
    # If previous_data exists and has {"fueleco": ...} enriched data for 
    # models we just scraped, migrate that fuel economy data into new_data 
    # instead of blowing it away so the user doesn't lose their data!
    # ----------------------------------------------------------------------
    if previous_data and previous_data.get("by_make"):
        for make, models in new_data["by_make"].items():
            prev_make = previous_data["by_make"].get(make, {})
            for model, new_eligibility in list(models.items()):
                prev_model_data = prev_make.get(model)
                
                # If the previous payload for this model was upgraded to a dict by 
                # the enrichment script, copy over its 'fueleco' value
                if isinstance(prev_model_data, dict) and "fueleco" in prev_model_data:
                    models[model] = {
                        "eligibility": new_eligibility,
                        "fueleco": prev_model_data.get("fueleco")
                    }

    save_current_run(new_data, DATA_FILE)

    # ======================================================================
    # FINAL STATUS
    # ======================================================================

    print()
    print(f"Saved {len(captured)} makes, {total_models} models total.")
    print()

    if previous_data is None:
        print("New baseline JSON created:")
    else:
        print("Previous JSON successfully overwritten with the new scrape:")

    print(DATA_FILE)
    print()


# ============================================================================
# START
# ============================================================================

if __name__ == "__main__":
    run()