"""
One-time fix: strip the "Down" suffix from all make keys in the
uber_eligible_vehicles_melbourne.json file, and reset fueleco to null
so the enrichment script re-looks up everything with clean names.
"""

import json
import os
import re

JSON_PATH = os.path.join(
    "uber_vehicle_runs",
    "uber_eligible_vehicles_melbourne.json"
)


def clean_make_name(name):
    return re.sub(r"\s*(Down|Up|▼|▲|🔽|🔼)$", "", str(name), flags=re.I).strip()


def main():
    with open(JSON_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    by_make = data.get("by_make", {})
    cleaned = {}
    fixes = 0

    for make, models in by_make.items():
        clean = clean_make_name(make)
        if clean != make:
            fixes += 1
            print(f"  {make!r}  ->  {clean!r}")

        # Reset fueleco to null so enrichment re-looks up everything
        clean_models = {}
        for model_name, value in models.items():
            if isinstance(value, dict):
                value["fueleco"] = None
            clean_models[model_name] = value

        # Merge if the clean name already exists (e.g. if both
        # "Toyota" and "ToyotaDown" existed, although unlikely)
        if clean in cleaned:
            cleaned[clean].update(clean_models)
        else:
            cleaned[clean] = clean_models

    data["by_make"] = cleaned

    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    total = sum(len(m) for m in cleaned.values())
    print(f"\nFixed {fixes} make names.")
    print(f"Total vehicles: {total}")
    print(f"All fueleco values reset to null.")
    print(f"Saved: {JSON_PATH}")


if __name__ == "__main__":
    main()
