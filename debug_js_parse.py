"""
Debug JS.
"""
import sys
sys.path.insert(0, ".")
from playwright.sync_api import sync_playwright
import json

GVG_URL = "https://greenvehicleguide.gov.au/Vehicle/Search"

def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
            accept_downloads=True,
        )
        page = context.new_page()
        page.goto(GVG_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)

        page.locator("#VS_4_SelectedManufacturer").select_option(label="Toyota")
        page.wait_for_timeout(2000)
        page.locator("#VS_4_VehicleModel").select_option(value="CAMRY")
        page.locator("#submitType4").click(timeout=5000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except:
            pass
        page.wait_for_timeout(3000)

        debug_data = page.evaluate("""
            () => {
                const table = document.querySelector('table');
                if (!table) return {error: 'no table found'};

                const rows = Array.from(table.querySelectorAll('tr'));
                const headerRows = rows.filter(r => r.querySelectorAll('th').length > 0);
                
                const groupHeaders = Array.from(headerRows[0].querySelectorAll('th'));
                const groupNames = [];
                groupHeaders.forEach(th => {
                    const name = (th.textContent || '').trim().toLowerCase();
                    const span = th.colSpan || 1;
                    for (let i = 0; i < span; i++) {
                        groupNames.push(name);
                    }
                });

                const subHeaders = Array.from(headerRows[headerRows.length - 1].querySelectorAll('th'))
                    .map(th => (th.textContent || '').trim().toLowerCase());

                let fuelCombIdx = -1;
                let whkmIdx = -1;
                const dbgMatch = [];
                for (let i = 0; i < subHeaders.length; i++) {
                    const sub = subHeaders[i];
                    const group = i < groupNames.length ? groupNames[i] : '';
                    
                    dbgMatch.push({i, sub, group});

                    if (fuelCombIdx === -1 && sub === 'comb' && group.includes('fuel consumption')) {
                        fuelCombIdx = i;
                    }
                    if (sub.includes('wh/km') || sub.includes('kwh')) {
                        whkmIdx = i;
                    }
                }

                return {
                    groupNames,
                    subHeaders,
                    dbgMatch,
                    fuelCombIdx,
                    whkmIdx
                };
            }
        """)

        with open("js_debug.json", "w") as f:
            json.dump(debug_data, f, indent=2)
        print("Done. Saved to js_debug.json")
        browser.close()

if __name__ == "__main__":
    run()
