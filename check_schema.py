import json

with open("uber_vehicle_runs/uber_eligible_vehicles_melbourne.json", encoding="utf-8") as f:
    data = json.load(f)

print("top-level keys:", list(data.keys()))
print("by_make:", data["by_make"])
print()

raw = data.get("raw_responses", [])
print("raw_responses length:", len(raw))
print()

if raw:
    first = raw[0]
    print("type of raw_responses[0]:", type(first))
    if isinstance(first, dict):
        print("keys of raw_responses[0]:", list(first.keys()))
        print()
        print("raw_responses[0] (truncated):")
        print(json.dumps(first, indent=2, ensure_ascii=False)[:2000])