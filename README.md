# Uber Vehicle Scraper & Green Vehicle Guide Enrichment

This repository contains an automated pipeline designed to extract Uber-eligible vehicles and enrich them with official fuel economy data from the Australian Government's Green Vehicle Guide (GVG). It's incredibly useful for rideshare drivers and fleet managers looking to easily compare ride-eligible options with their real-world fuel/energy consumption costs.

## Features

1. **Uber Vehicle Scraping:**
   - Automatically crawls and parses the Uber eligible vehicles page.
   - Extracts all makes and models cleanly (resolving dynamic UI states).
   - Generates a structured JSON dataset `uber_eligible_vehicles_melbourne.json`.

2. **Green Vehicle Guide (GVG) Enrichment:**
   - Automated web navigation utilizing Microsoft Playwright.
   - Cross-references the scraped Uber vehicles with the GVG database.
   - Extracts specific fuel consumption metrics (L/100km) and energy consumption (kWh/100km) directly from the GVG HTML result tables.
   - Saves results back into the JSON file and uses a persistent cache (`fuel_economy_cache.json`) to prevent redundant searches and rate limits.

## Project Structure

- `scrape_uber_vehicles.py`: The initial web scraper that creates the base dataset of Uber models.
- `enrich_fueleco.py`: The data enrichment pipeline that matches vehicles against the GVG.
- `uber_vehicle_runs/`: Output directory containing the compiled and enriched JSON dataset.
- `fuel_economy_cache.json`: Local cache to speed up subsequent enrichment runs.

## Prerequisites

- **Python 3.10+**
- **Playwright** (for headless browser automation)

```bash
pip install playwright
playwright install chromium
```

## Usage

**Step 1: Scrape Uber Vehicles**

```bash
python scrape_uber_vehicles.py
```

This will generate the initial dataset in `uber_vehicle_runs/`.

**Step 2: Enrich with Fuel Economy Data**

```bash
python enrich_fueleco.py
```

This script will open a headless browser, search for every make and model in the dataset, and populate the `fueleco` variable.

## Technical Details

The web components utilize robust error handling for asynchronous UI events on the GVG. Because GVG extensively uses table `colspans` and dynamic AJAX rendering, the parser executes localized JavaScript within the Playwright context to build reliable column mappings for robust metric extractions.
