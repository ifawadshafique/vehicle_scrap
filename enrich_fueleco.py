"""
Enrich an Uber eligible-vehicles JSON file with Australian fuel/energy economy.

Source:
    Australian Government Green Vehicle Guide
    https://greenvehicleguide.gov.au/Vehicle/Search

Input:
    uber_vehicle_runs/uber_eligible_vehicles_melbourne.json
    (produced by scrape_uber_vehicles.py, which reads
    https://www.uber.com/au/en/eligible-vehicles/?city=melbourne)

The current JSON shape produced by scrape_uber_vehicles.py is:

    {
        "scraped_at": "...",
        "by_make": {
            "Toyota": {
                "Alphard": "2011 (UberXL, Uber Max, UberX) / 2019 (Comfort)",
                ...
            },
            ...
        }
    }

What this script does
---------------------
For every make/model in `by_make`, it searches the Green Vehicle Guide,
collects all matching Australian variants (across years, engines,
transmissions, drivetrains), and writes a model-level `fueleco` value.

STRICT SCHEMA
-------------
Every vehicle entry ends up with EXACTLY two keys:

    {
        "eligibility": "2011 (UberX) / 2019 (Comfort)",   # untouched, from Uber
        "fueleco":     "5.0-8.1 L/100km"                  # added by this script
    }

No other fields (e.g. "seats", "price", "co2", etc.) are ever written, even
if the Green Vehicle Guide page/CSV exposes them. `ensure_model_object()`
strips anything outside {"eligibility", "fueleco"} on every run, so the
schema stays clean regardless of what GVG's site returns.

Because fuel economy varies by year, engine, transmission and drivetrain,
`fueleco` is deliberately stored as a RANGE when more than one official
combined figure is found -- this is how "year and all variants" get
represented, without inventing a separate structure for each one.

Examples:
    "4.0 L/100km"
    "5.0-8.1 L/100km"
    "12.8-16.0 kWh/100km"
    "1.7-8.5 L/100km; 17.2-21.0 kWh/100km"

If no reliable match is found:
    "fueleco": null

Install:
    pip install playwright
    playwright install chromium

Run:
    python enrich_fueleco.py uber_vehicle_runs/uber_eligible_vehicles_melbourne.json

Optional:
    python enrich_fueleco.py input.json output.json

The script keeps a cache in:
    fuel_economy_cache.json

so already-researched make/models are not looked up again -- this is what
makes it safe to run against a file with 1000, 2000, or more vehicles:
every result is cached and the output JSON is saved after every single
lookup, so an interrupted run loses nothing.
"""

import csv
import io
import json
import os
import re
import sys
import time
from pathlib import Path


GVG_SEARCH_URL = "https://greenvehicleguide.gov.au/Vehicle/Search"
CACHE_FILE = "fuel_economy_cache.json"

DEFAULT_INPUT = os.path.join(
    "uber_vehicle_runs",
    "uber_eligible_vehicles_melbourne.json"
)

DEFAULT_OUTPUT = os.path.join(
    "uber_vehicle_runs",
    "uber_eligible_vehicles_melbourne.json"
)


# ---------------------------------------------------------------------------
# TEXT HELPERS
# ---------------------------------------------------------------------------

def normalise_name(value):
    """
    Normalise make/model names for fuzzy matching.

    Examples:
        Land Cruiser -> landcruiser
        C-HR         -> chr
        E-Tron GT    -> etrongt
    """
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def clean_make_name(name):
    """
    Strip the trailing 'Down' (or 'Up', arrow chars) that the Uber scraper
    sometimes captures from <summary> accordion elements.

    Examples:
        'Alfa RomeoDown' -> 'Alfa Romeo'
        'BMWDown'        -> 'BMW'
        'Toyota'         -> 'Toyota'   (no change)
    """
    return re.sub(r"\s*(Down|Up|▼|▲|🔽|🔼)$", "", str(name), flags=re.I).strip()


def parse_number(value):
    """
    Extract the first numeric value from a CSV/text cell.

    Returns float or None.
    """
    if value is None:
        return None

    text = str(value).strip()

    if not text or text.lower() in {
        "n/a", "na", "-", "--", "none", "null"
    }:
        return None

    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))

    if not match:
        return None

    try:
        return float(match.group())
    except ValueError:
        return None


def unique_sorted(values):
    """
    Clean, deduplicate and sort numeric values.
    """
    clean = []

    for value in values:
        if value is None:
            continue

        if value < 0:
            continue

        clean.append(round(float(value), 3))

    return sorted(set(clean))


def fmt_number(value):
    """
    Human friendly numeric formatting.
    """
    if abs(value - round(value)) < 1e-9:
        return f"{value:.1f}"

    text = f"{value:.2f}".rstrip("0").rstrip(".")

    if "." not in text:
        text += ".0"

    return text


def format_range(values, unit):
    """
    Convert numeric values into a single value or min-max range.
    """
    values = unique_sorted(values)

    if not values:
        return None

    lo = values[0]
    hi = values[-1]

    if abs(lo - hi) < 1e-9:
        return f"{fmt_number(lo)} {unit}"

    return f"{fmt_number(lo)}\u2013{fmt_number(hi)} {unit}"


def combine_economy(fuel_values, electricity_values):
    """
    Return one fueleco string covering every variant/year matched.
    """
    parts = []

    fuel = format_range(fuel_values, "L/100km")
    electricity = format_range(electricity_values, "kWh/100km")

    if fuel:
        parts.append(fuel)

    if electricity:
        parts.append(electricity)

    return "; ".join(parts) if parts else None


# ---------------------------------------------------------------------------
# JSON HELPERS
# ---------------------------------------------------------------------------

def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json_atomic(data, path):
    """
    Save safely: write a temporary file first, then replace the destination.

    On Windows, os.replace() fails with PermissionError if the
    destination file is currently open in another program (Notepad,
    Excel, an editor's preview pane, etc.) or briefly locked by a
    background scanner. Since this function is called after every
    single model lookup, a transient lock shouldn't be allowed to
    crash a run that may be hours into 600+ lookups -- so this retries
    a few times with a short delay, and if it's still locked, leaves
    the completed .tmp file in place (with a warning) rather than
    losing the work or crashing.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_suffix(path.suffix + ".tmp")

    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    last_error = None

    for attempt in range(5):
        try:
            os.replace(temp_path, path)
            return
        except PermissionError as e:
            last_error = e
            time.sleep(1.0)

    print()
    print(f"WARNING: could not update {path} -- it appears to be open in "
          f"another program (close Notepad/Excel/editor and any preview "
          f"pane showing this file). This run's progress is safe in "
          f"{temp_path}, and the next successful save will include it.")
    print(f"Underlying error: {last_error}")


def load_cache():
    if not os.path.isfile(CACHE_FILE):
        return {}

    try:
        return load_json(CACHE_FILE)
    except Exception:
        return {}


def save_cache(cache):
    save_json_atomic(cache, CACHE_FILE)


def get_primary_vehicle_tree(data):
    """
    scrape_uber_vehicles.py now produces a flat {make: {model: eligibility}}
    map directly under "by_make" -- no extra nesting.
    """
    try:
        tree = data["by_make"]
    except Exception:
        raise ValueError("Could not find 'by_make' in the JSON file.")

    if not isinstance(tree, dict):
        raise ValueError("'by_make' is not an object as expected.")

    return tree


def ensure_model_object(value):
    """
    Convert a raw Uber eligibility string, or any previously-enriched
    object, into EXACTLY:

        {"eligibility": <original Uber string, untouched>,
         "fueleco": <existing value or None>}

    Any other key (e.g. "seats") that may have ended up on the object is
    dropped here. This is the single choke point that guarantees the
    output schema never grows beyond these two fields.
    """
    if isinstance(value, dict):
        eligibility = value.get("eligibility")
        fueleco = value.get("fueleco")
    else:
        eligibility = value
        fueleco = None

    return {
        "eligibility": eligibility,
        "fueleco": fueleco,
    }


def ensure_enriched_schema(data):
    """
    Normalise every vehicle object in by_make to the strict
    {"eligibility", "fueleco"} schema.
    """
    primary = get_primary_vehicle_tree(data)

    for make, models in list(primary.items()):
        for model, value in list(models.items()):
            models[model] = ensure_model_object(value)

    return data


def set_fueleco_everywhere(data, make, model, fueleco):
    """
    Set the fuel economy value on this make/model, always going
    through ensure_model_object() so the schema stays clean.
    """
    primary = get_primary_vehicle_tree(data)

    if make in primary and model in primary[make]:
        obj = ensure_model_object(primary[make][model])
        obj["fueleco"] = fueleco
        primary[make][model] = obj


# ---------------------------------------------------------------------------
# PLAYWRIGHT / GVG HELPERS
# ---------------------------------------------------------------------------

def option_records(select):
    return select.locator("option").evaluate_all(
        """
        options => options.map(o => ({
            text: (o.textContent || '').trim(),
            value: o.value
        }))
        """
    )


def find_select_containing_option(page, target, exclude=None):
    target_norm = normalise_name(target)

    selects = page.locator("select")
    count = selects.count()

    for i in range(count):
        select = selects.nth(i)

        if exclude is not None and i == exclude:
            continue

        try:
            options = option_records(select)
        except Exception:
            continue

        for option in options:
            if normalise_name(option["text"]) == target_norm:
                return i, select, option

    return None, None, None


def find_best_option(select, target):
    options = option_records(select)
    target_norm = normalise_name(target)

    for option in options:
        if normalise_name(option["text"]) == target_norm:
            return option

    candidates = []

    for option in options:
        option_norm = normalise_name(option["text"])

        if not option_norm:
            continue

        if target_norm in option_norm or option_norm in target_norm:
            candidates.append(option)

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: abs(len(normalise_name(item["text"])) - len(target_norm))
    )

    return candidates[0]


def select_option_record(select, option):
    if option is None:
        return False

    try:
        if option.get("value"):
            select.select_option(value=option["value"])
        else:
            select.select_option(label=option["text"])
        return True
    except Exception:
        try:
            select.select_option(label=option["text"])
            return True
        except Exception:
            return False


def set_largest_results_limit(page):
    """
    Choose the largest 'results per page' option, if the form has one,
    to capture as many variants/years as possible in one search.
    """
    selects = page.locator("select")

    for i in range(selects.count()):
        select = selects.nth(i)

        try:
            options = option_records(select)
        except Exception:
            continue

        numeric = []

        for option in options:
            text = option["text"].strip()

            if re.fullmatch(r"\d+", text):
                numeric.append((int(text), option))

        if len(numeric) >= 2:
            numeric.sort(key=lambda x: x[0])
            largest_value, largest_option = numeric[-1]

            if largest_value >= 20:
                try:
                    select_option_record(select, largest_option)
                except Exception:
                    pass


def click_search(page):
    # Try the known explicit search button ID first
    try:
        explicit_btn = page.locator("#submitType4")
        if explicit_btn.count() > 0:
            explicit_btn.first.click(timeout=5000)
            return True
    except Exception:
        pass

    # Fallback to scanning submit buttons
    submits = page.locator("button[type='submit'], input[type='submit']")

    for i in range(submits.count()):
        element = submits.nth(i)

        try:
            text = element.get_attribute("value") or element.inner_text() or ""

            if "search" in text.lower():
                element.click(timeout=5000)
                return True
        except Exception:
            continue

    return False

def download_results_csv(page):
    links = page.locator("a")
    candidates = []

    for i in range(links.count()):
        link = links.nth(i)

        try:
            text = (link.inner_text(timeout=250) or "").strip()
            href = link.get_attribute("href") or ""
        except Exception:
            continue

        combined = f"{text} {href}".lower()

        if "csv" in combined:
            candidates.append(link)

    for link in candidates:
        try:
            with page.expect_download(timeout=10000) as download_info:
                link.click(timeout=5000)

            download = download_info.value
            temp_path = download.path()

            if not temp_path:
                continue

            with open(temp_path, "r", encoding="utf-8-sig", errors="replace") as f:
                return f.read()
        except Exception:
            continue

    return None


# ---------------------------------------------------------------------------
# CSV PARSING
# ---------------------------------------------------------------------------
#
# NOTE: only fuel and electricity/energy consumption columns are ever read.
# Even if the GVG CSV includes a "Seats" column, this parser never looks
# at it, and ensure_model_object() would strip it even if it somehow did.

def classify_header(header):
    text = re.sub(r"\s+", " ", str(header).lower()).strip()
    compact = normalise_name(text)

    if (
        "fuel" in text
        and ("consumption" in text or "l/100" in text or "l100" in compact)
        and ("combined" in text or "comb" in text)
    ):
        return "fuel"

    if compact in {
        "fuelconsumptioncombined",
        "combinedfuelconsumption",
        "fuelcomb",
        "combfuel",
        "combinedl100km",
        "combl100km",
    }:
        return "fuel"

    if (
        ("electric" in text or "energy" in text or "wh/km" in text or "kwh/100" in text)
        and ("consumption" in text or "wh/km" in text or "kwh/100" in text)
        and (
            "combined" in text
            or "comb" in text
            or "kwh/100" in text
            or "wh/km" in text
        )
    ):
        return "electricity"

    if compact in {
        "electricityconsumption",
        "energyconsumption",
        "combinedenergyconsumption",
        "combinedelectricityconsumption",
        "whkm",
        "kwh100km",
    }:
        return "electricity"

    return None


def parse_gvg_csv(csv_text):
    if not csv_text:
        return [], []

    sample = csv_text[:5000]

    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except Exception:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(csv_text), dialect=dialect)

    if not reader.fieldnames:
        return [], []

    fuel_headers = []
    electric_headers = []

    for header in reader.fieldnames:
        classification = classify_header(header)

        if classification == "fuel":
            fuel_headers.append(header)
        elif classification == "electricity":
            electric_headers.append(header)

    rows = list(reader)

    fuel_values = []
    electricity_values = []

    for row in rows:
        for header in fuel_headers:
            value = parse_number(row.get(header))

            if value is not None:
                fuel_values.append(value)

        for header in electric_headers:
            value = parse_number(row.get(header))

            if value is not None:
                header_text = str(header).lower()

                if "wh/km" in header_text and "kwh" not in header_text:
                    value = value / 10.0

                electricity_values.append(value)

    if not fuel_values and not electricity_values:
        for row in rows:
            for header, cell in row.items():
                value = parse_number(cell)

                if value is None:
                    continue

                h = str(header).lower()

                if "l/100" in h:
                    fuel_values.append(value)
                elif "kwh/100" in h:
                    electricity_values.append(value)
                elif "wh/km" in h:
                    electricity_values.append(value / 10.0)

    return unique_sorted(fuel_values), unique_sorted(electricity_values)


def parse_results_page_text(page):
    try:
        text = page.locator("body").inner_text(timeout=5000)
    except Exception:
        return [], []

    fuel_values = []
    electricity_values = []

    fuel_patterns = [
        r"Fuel consumption\s*\(L/100km\).*?(\d+(?:\.\d+)?)",
        r"Combined\s+(\d+(?:\.\d+)?)\s+Urban",
    ]

    for pattern in fuel_patterns:
        for match in re.finditer(pattern, text, re.I | re.S):
            value = parse_number(match.group(1))

            if value is not None and value <= 40:
                fuel_values.append(value)

    electric_patterns = [
        r"Electricity consumption\s*\(kWh/100km\).*?(\d+(?:\.\d+)?)",
        r"kWh/100km\s+(\d+(?:\.\d+)?)",
    ]

    for pattern in electric_patterns:
        for match in re.finditer(pattern, text, re.I | re.S):
            value = parse_number(match.group(1))

            if value is not None and value <= 100:
                electricity_values.append(value)

    return unique_sorted(fuel_values), unique_sorted(electricity_values)


def parse_results_table(page):
    """
    Read fuel/energy consumption directly from the GVG results HTML table.

    The GVG table has two header rows:
      Row 0 (groups, with colspans):
        Details(5) | Tailpipe CO2(3) | Annual fuel cost(1) |
        Fuel consumption(3) | Energy consumption(1) | ...
      Row 1 (sub-columns):
        Model | Body | Engine | Transmission | Drivetrain |
        Comb | Urban | Extra |    <- CO2 group
        AUD($) |
        Comb | Urban | extra |    <- Fuel consumption group (L/100km)
        Wh/km |                   <- Energy consumption group
        Km | Emissions | tonnes | g/km | Range | Test Cycle

    This function uses colspans from row 0 to build a flat mapping of
    column index → group name, then finds the correct "Comb" under
    "Fuel consumption" (not the one under "Tailpipe CO2").
    """
    try:
        table_data = page.evaluate("""
            () => {
                const table = document.querySelector('table');
                if (!table) return null;

                const rows = Array.from(table.querySelectorAll('tr'));
                if (rows.length < 3) return null;

                // Find header rows (rows with <th> elements)
                const headerRows = rows.filter(r =>
                    r.querySelectorAll('th').length > 0
                );
                if (headerRows.length < 2) return null;

                // Row 0: group headers with colspans
                // Build a flat array: groupNames[colIdx] = group name
                const groupHeaders = Array.from(
                    headerRows[0].querySelectorAll('th')
                );
                const groupNames = [];
                groupHeaders.forEach(th => {
                    const name = (th.textContent || '').trim().toLowerCase();
                    const span = th.colSpan || 1;
                    for (let i = 0; i < span; i++) {
                        groupNames.push(name);
                    }
                });

                // Row 1: sub-column headers
                const subHeaders = Array.from(
                    headerRows[headerRows.length - 1].querySelectorAll('th')
                ).map(th => (th.textContent || '').trim().toLowerCase());

                // Find the fuel consumption "comb" column:
                // It's the "comb" sub-header where the group is "fuel consumption"
                let fuelCombIdx = -1;
                let whkmIdx = -1;

                for (let i = 0; i < subHeaders.length; i++) {
                    const sub = subHeaders[i];
                    const group = i < groupNames.length ? groupNames[i] : '';

                    if (fuelCombIdx === -1
                        && sub === 'comb'
                        && group.includes('fuel consumption')) {
                        fuelCombIdx = i;
                    }

                    if (sub.includes('wh/km') || sub.includes('kwh')) {
                        whkmIdx = i;
                    }
                }

                // Read data rows (rows with <td> elements)
                const dataRows = rows.filter(r =>
                    r.querySelectorAll('td').length > 3
                );

                const fuelValues = [];
                const electricValues = [];

                dataRows.forEach(row => {
                    const cells = Array.from(row.querySelectorAll('td'))
                        .map(td => (td.textContent || '').trim());

                    if (fuelCombIdx >= 0 && fuelCombIdx < cells.length) {
                        const val = parseFloat(cells[fuelCombIdx]);
                        if (!isNaN(val) && val > 0 && val <= 40) {
                            fuelValues.push(val);
                        }
                    }

                    if (whkmIdx >= 0 && whkmIdx < cells.length) {
                        const raw = cells[whkmIdx];
                        if (raw && raw.toLowerCase() !== 'n/a') {
                            const val = parseFloat(raw);
                            if (!isNaN(val) && val > 0 && val <= 500) {
                                electricValues.push(val);
                            }
                        }
                    }
                });

                return {
                    fuelCombIdx: fuelCombIdx,
                    whkmIdx: whkmIdx,
                    fuelValues: fuelValues,
                    electricValues: electricValues,
                    dataRowCount: dataRows.length
                };
            }
        """)
    except Exception:
        return [], []

    if not table_data:
        print("DEBUG table_data is None")
        return [], []

    print(f"DEBUG table_data: {table_data}")
    fuel_values = [v for v in table_data.get("fuelValues", []) if v is not None]
    electricity_raw = table_data.get("electricValues", [])

    # Wh/km -> kWh/100km conversion
    electricity_values = []
    for v in electricity_raw:
        if v is not None:
            if v > 10:
                # Likely Wh/km, convert to kWh/100km
                electricity_values.append(v / 10.0)
            else:
                electricity_values.append(v)

    return unique_sorted(fuel_values), unique_sorted(electricity_values)


# ---------------------------------------------------------------------------
# MODEL LOOKUP
# ---------------------------------------------------------------------------

def lookup_model(page, make, model):
    """
    Search Green Vehicle Guide for a make/model and pull every matching
    Australian variant (all years, engines, transmissions, drivetrains).

    Uses the known GVG select element IDs for reliable targeting:
        #VS_4_SelectedManufacturer  — make dropdown
        #VS_4_VehicleModel          — model dropdown (populated after make)

    The make name is cleaned ("Down" suffix stripped) before matching.

    Returns:
        (fueleco, diagnostic_message)
    """
    # Clean the make name defensively
    clean_make = clean_make_name(make)

    page.goto(GVG_SEARCH_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(700)

    # --- Select MAKE using known GVG element ID ---
    make_select = page.locator("#VS_4_SelectedManufacturer")

    if make_select.count() == 0:
        # Fallback: scan all selects
        _, make_select_fb, make_option_fb = find_select_containing_option(page, clean_make)
        if make_select_fb is None:
            return None, f"make not found (tried '{clean_make}')"
        if not select_option_record(make_select_fb, make_option_fb):
            return None, "could not select make"
    else:
        make_option = find_best_option(make_select, clean_make)
        if make_option is None:
            return None, f"make not found in GVG dropdown (tried '{clean_make}')"
        if not select_option_record(make_select, make_option):
            return None, "could not select make"

    # Wait for model dropdown to populate after make selection
    page.wait_for_timeout(1200)

    # --- Select MODEL using known GVG element ID ---
    model_select = page.locator("#VS_4_VehicleModel")

    if model_select.count() == 0:
        return None, "model dropdown not found"

    model_option = find_best_option(model_select, model)

    if model_option is None:
        return None, "model not found"

    matched_model_text = model_option["text"]

    if not select_option_record(model_select, model_option):
        return None, "could not select model"

    # (Removed set_largest_results_limit as it broke the form)

    if not click_search(page):
        return None, "search button not found"

    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        page.wait_for_timeout(2500)

    csv_text = download_results_csv(page)

    if csv_text:
        fuel_values, electricity_values = parse_gvg_csv(csv_text)
    else:
        page.screenshot(path="test_lookup_before_table.png", full_page=True)
        with open("test_lookup_before_table.html", "w", encoding="utf-8") as f:
            f.write(page.content())
        # Try reading the HTML table directly (most reliable)
        fuel_values, electricity_values = parse_results_table(page)

        # Fall back to regex-based text parsing
        if not fuel_values and not electricity_values:
            fuel_values, electricity_values = parse_results_page_text(page)

    fueleco = combine_economy(fuel_values, electricity_values)

    if not fueleco:
        return (
            None,
            f"no consumption data found (GVG model matched: {matched_model_text})",
        )

    return fueleco, f"matched GVG model: {matched_model_text}"


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    input_file = sys.argv[1] if len(sys.argv) >= 2 else DEFAULT_INPUT
    output_file = sys.argv[2] if len(sys.argv) >= 3 else input_file

    if not os.path.isfile(input_file):
        print(f"Input file not found: {input_file}")
        sys.exit(1)

    from playwright.sync_api import sync_playwright

    data = load_json(input_file)
    data = ensure_enriched_schema(data)

    vehicle_tree = get_primary_vehicle_tree(data)
    cache = load_cache()

    total = sum(len(models) for models in vehicle_tree.values())

    matched = 0
    unmatched = 0
    cached_count = 0
    processed = 0

    print()
    print(f"Vehicles/models to process: {total}")
    print(f"Input:  {input_file}")
    print(f"Output: {output_file}")
    print()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)

        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
            accept_downloads=True,
        )

        page = context.new_page()

        for make, models in vehicle_tree.items():
            for model in models.keys():
                processed += 1

                cache_key = f"{normalise_name(clean_make_name(make))}::{normalise_name(model)}"

                if cache_key in cache:
                    fueleco = cache[cache_key].get("fueleco")
                    diagnostic = cache[cache_key].get("diagnostic", "cache")
                    cached_count += 1
                else:
                    print(f"[{processed}/{total}] {make} {model}")

                    try:
                        fueleco, diagnostic = lookup_model(page, make, model)
                    except Exception as e:
                        fueleco = None
                        diagnostic = f"lookup error: {type(e).__name__}: {e}"

                    cache[cache_key] = {
                        "make": make,
                        "model": model,
                        "fueleco": fueleco,
                        "diagnostic": diagnostic,
                    }

                    save_cache(cache)

                set_fueleco_everywhere(data, make, model, fueleco)

                if fueleco:
                    matched += 1
                    print(f"    -> {fueleco}")
                else:
                    unmatched += 1
                    print(f"    -> NOT FOUND ({diagnostic})")

                save_json_atomic(data, output_file)

                page.wait_for_timeout(250)

        browser.close()

    print()
    print("=" * 70)
    print("Fuel-economy enrichment complete.")
    print(f"Matched:      {matched}")
    print(f"Not matched:  {unmatched}")
    print(f"From cache:   {cached_count}")
    print(f"Total:        {total}")
    print()
    print(f"Saved: {output_file}")
    print(f"Cache: {CACHE_FILE}")
    print("=" * 70)


if __name__ == "__main__":
    main()