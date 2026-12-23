#!/usr/bin/env python3
"""
End-to-end verification of the generated static site (Playwright + headless Chromium).

  python3 scripts/verify_site.py

What it does
  * serves dist/ with a temporary local HTTP server (stopped before exit)
  * loads the home page, Maine and Texas state pages at desktop and mobile sizes
  * fails on any console error / uncaught page error / JS calculator error
  * cross-checks the in-browser calculator against the Python reference engine (scripts/calc.py)
  * exercises interactive controls (state switch, load mode, presets, installed cost payback)
  * checks mobile layout for horizontal overflow
  * saves preview screenshots to downloads/us-energy-calc-preview-*.png

Requires: pip install playwright && python3 -m playwright install chromium
"""
from __future__ import annotations

import functools
import json
import sys
import threading
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
WORKSPACE = ROOT.parent.parent
SHOT_DIR = WORKSPACE / "downloads"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calc  # noqa: E402


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):  # silence request logging
        pass


def start_server(directory: Path):
    handler = functools.partial(QuietHandler, directory=str(directory))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


def main() -> int:
    from playwright.sync_api import sync_playwright

    ds = calc.load_dataset()
    states = {s["postal"]: s for s in ds["states"]}
    httpd, port = start_server(DIST)
    base = f"http://127.0.0.1:{port}"
    SHOT_DIR.mkdir(exist_ok=True)
    report: dict = {"base_url": base, "checks": [], "console_errors": [], "screenshots": [],
                    "cross_check": [], "interactions": []}
    failures: list[str] = []

    def ok(name: str, cond: bool, detail: str = ""):
        report["checks"].append({"name": name, "ok": bool(cond), "detail": detail})
        if not cond:
            failures.append(f"{name}: {detail}")
        print(("PASS  " if cond else "FAIL  ") + name + (f" — {detail}" if detail else ""))

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # ---------------------------------------------------------------- desktop
            ctx = browser.new_context(viewport={"width": 1366, "height": 1100}, device_scale_factor=1)
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))

            # --- home
            page.goto(base + "/index.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            ok("home calculator initialised", True)
            errs = page.evaluate("window.__UEC_ERRORS")
            ok("home JS errors empty", errs == [], str(errs))
            h1 = page.inner_text("h1")
            ok("home H1 present", "Heat Pump" in h1, h1)
            verdict = page.inner_text("#verdict-title")
            ok("home verdict rendered", "$" in verdict, verdict)
            hp_home = page.inner_text("#res-hp-annual")
            gas_home = page.inner_text("#res-gas-annual")
            ok("home results populated", hp_home.startswith("$") and gas_home.startswith("$"), f"{hp_home} vs {gas_home}")
            # overflow check
            ow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("home desktop: no horizontal overflow", ow <= 1, f"overflow={ow}px")
            shot = SHOT_DIR / "us-energy-calc-preview-home-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- cross-check JS engine against Python engine (home page context)
            scen = [
                ("default-US", {"loadMmbtu": calc.heating_load_mmbtu(2000, 0.28, ds["us_summary"]["hdd_mean"]),
                                "elecPerKwh": ds["us_summary"]["elec_cents_kwh"] / 100, "gasPerTherm": ds["us_summary"]["gas_usd_therm"],
                                "hspf2": 8.5, "afuePct": 80, "auxShare": 0}),
                ("cold-climate", {"loadMmbtu": 104.3, "elecPerKwh": 0.3044, "gasPerTherm": 1.8621,
                                  "hspf2": 9.5, "afuePct": 95, "auxShare": 0.05}),
                ("expensive-elec", {"loadMmbtu": 37.8, "elecPerKwh": 0.3278, "gasPerTherm": 2.0318,
                                    "hspf2": 7.5, "afuePct": 80, "auxShare": 0.15}),
            ]
            for name, inp in scen:
                js = page.evaluate("(i) => window.UECCalc.compute(i)", inp)
                py = calc.compute(inp["loadMmbtu"], inp["elecPerKwh"], inp["gasPerTherm"], inp["hspf2"], inp["afuePct"], inp["auxShare"])
                pairs = [("hpAnnual", py["hp_annual"]), ("gasAnnual", py["gas_annual"]), ("annualDiff", py["annual_diff"]),
                         ("breakevenRatio", py["breakeven_ratio"]), ("co2HpKg", py["co2_hp_kg"]), ("co2GasKg", py["co2_gas_kg"])]
                max_rel = max(abs(js[k] - v) / max(abs(v), 1e-9) for k, v in pairs)
                same_flag = js["cheaper"] == py["cheaper"]
                report["cross_check"].append({"scenario": name, "max_rel_diff": max_rel, "cheaper_js": js["cheaper"], "cheaper_py": py["cheaper"]})
                ok(f"JS/Python cross-check: {name}", max_rel < 1e-9 and same_flag, f"max_rel_diff={max_rel:.2e}, cheaper={js['cheaper']}")

            # --- Maine state page
            page.goto(base + "/states/maine.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            ok("Maine page: state preset applied", page.input_value("#state") == "ME" and page.input_value("#elec-price") == "0.3044",
               f"state={page.input_value('#state')} elec={page.input_value('#elec-price')} gas={page.input_value('#gas-price')} hdd={page.input_value('#hdd')}")
            ok("Maine page: HDD preset from NOAA", page.input_value("#hdd") == "7758", page.input_value("#hdd"))
            expected_me = calc.compute_for_state(states["ME"])
            me_hp = page.inner_text("#res-hp-annual")
            me_gas = page.inner_text("#res-gas-annual")
            ok("Maine page: results match Python engine",
               me_hp == f"${expected_me['hp_annual']:,.0f}" and me_gas == f"${expected_me['gas_annual']:,.0f}",
               f"{me_hp} vs {me_gas} (python {expected_me['hp_annual']:.2f} / {expected_me['gas_annual']:.2f})")
            ok("Maine page: verdict says gas cheaper", "Gas furnace" in page.inner_text("#verdict-title"), page.inner_text("#verdict-title"))
            ok("Maine page: no JS errors", page.evaluate("window.__UEC_ERRORS") == [], str(page.evaluate("window.__UEC_ERRORS")))
            ow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("Maine desktop: no horizontal overflow", ow <= 1, f"overflow={ow}px")
            shot = SHOT_DIR / "us-energy-calc-preview-maine-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- interactions on Maine page
            page.select_option("#state", "TX")
            tx_elec = page.input_value("#elec-price")
            tx_hdd = page.input_value("#hdd")
            report["interactions"].append({"action": "state -> TX", "elec": tx_elec, "hdd": tx_hdd,
                                           "verdict": page.inner_text("#verdict-title")})
            ok("State switch to TX updates rates & HDD", tx_elec == "0.1617" and tx_hdd == "1818", f"elec={tx_elec}, hdd={tx_hdd}")
            exp_tx = calc.compute_for_state(states["TX"])
            ok("TX results match Python", page.inner_text("#res-hp-annual") == f"${exp_tx['hp_annual']:,.0f}" and
               page.inner_text("#res-gas-annual") == f"${exp_tx['gas_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')}")

            page.select_option("#hp-preset", "9.5")
            ok("HP preset 9.5 sets HSPF2", page.input_value("#hspf2") == "9.5", page.input_value("#hspf2"))
            page.select_option("#afue-preset", "95")
            ok("AFUE preset 95 sets AFUE", page.input_value("#afue") == "95", page.input_value("#afue"))
            page.fill("#hspf2", "10.2")
            ok("Editing HSPF2 switches preset to custom", page.input_value("#hp-preset") == "custom", page.input_value("#hp-preset"))
            page.locator('label:has(input[name="loadmode"][value="direct"])').click()
            ok("Direct load mode shows direct field", page.is_visible("#load-direct") and not page.is_visible("#sqft"))
            page.fill("#load-direct", "80")
            direct_load = page.inner_text("#load-display")
            ok("Direct load applied", direct_load.startswith("80.0 MMBtu"), direct_load)
            # installed cost difference -> payback card
            page.locator("details.advanced summary").click()
            page.fill("#install-diff", "5000")
            ok("Payback card appears with installed cost", page.is_visible("#payback-card"), page.inner_text("#payback-years"))
            report["interactions"].append({"action": "advanced", "payback": page.inner_text("#payback-years"),
                                           "net": page.inner_text("#payback-net")})

            # --- Texas page
            page.goto(base + "/states/texas.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            exp_tx = calc.compute_for_state(states["TX"])
            ok("Texas page: preset & results",
               page.input_value("#state") == "TX" and page.inner_text("#res-hp-annual") == f"${exp_tx['hp_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')} · {page.inner_text('#verdict-title')}")
            ok("Texas page: verdict says heat pump cheaper", "Heat pump" in page.inner_text("#verdict-title"), page.inner_text("#verdict-title"))
            ok("Texas page: no JS errors", page.evaluate("window.__UEC_ERRORS") == [])
            shot = SHOT_DIR / "us-energy-calc-preview-texas-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- methodology page
            page.goto(base + "/methodology.html", wait_until="networkidle")
            ok("Methodology page loads", "Methodology" in page.title(), page.title())
            ok("Methodology lists update log rows", page.locator("table.update-log tbody tr").count() >= 1)

            # --- states index page
            page.goto(base + "/states/index.html", wait_until="networkidle")
            ok("States index lists 51 states", page.locator("table.data tbody tr").count() == 51,
               str(page.locator("table.data tbody tr").count()))

            # --- internal link check on all pages (headless DOM)
            page.goto(base + "/index.html", wait_until="domcontentloaded")
            bad_links = page.evaluate("""async () => {
                const urls = [];
                const pages = ['/index.html', '/states/index.html', '/methodology.html',
                               '/states/maine.html', '/states/texas.html', '/states/hawaii.html',
                               '/states/district-of-columbia.html', '/states/alaska.html'];
                const bad = [];
                for (const p of pages) {
                    const html = await (await fetch(p)).text();
                    const doc = new DOMParser().parseFromString(html, 'text/html');
                    const links = [...doc.querySelectorAll('a[href]')].map(a => a.getAttribute('href'));
                    for (const href of links) {
                        if (!href || href.startsWith('#') || href.startsWith('http') || href.startsWith('mailto:')) continue;
                        const abs = new URL(href, location.origin + p).href;
                        const r = await fetch(abs, {method: 'HEAD'});
                        if (!r.ok) bad.push(p + ' -> ' + href + ' (' + r.status + ')');
                    }
                }
                return bad;
            }""")
            ok("Internal links resolve (sampled pages)", len(bad_links) == 0, "; ".join(bad_links[:5]))

            ctx.close()

            # ---------------------------------------------------------------- mobile
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
            mpage = mctx.new_page()
            merrors: list[str] = []
            mpage.on("console", lambda m: merrors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
            mpage.on("pageerror", lambda e: merrors.append(f"pageerror: {e}"))
            mpage.goto(base + "/index.html", wait_until="networkidle")
            mpage.wait_for_function("window.__UEC_READY === true", timeout=5000)
            mow = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("home mobile: no horizontal overflow", mow <= 1, f"overflow={mow}px")
            ok("home mobile: layout viewport is 390px (no shrink-to-fit)", mpage.evaluate("window.innerWidth") == 390,
               str(mpage.evaluate("window.innerWidth")))
            ok("home mobile: no JS errors", mpage.evaluate("window.__UEC_ERRORS") == [])
            ok("home mobile: results visible", mpage.is_visible("#results") and mpage.is_visible("#res-hp-annual"))
            hh = mpage.evaluate("document.querySelector('.site-header .wrap').getBoundingClientRect().height")
            ok("home mobile: header fits on one row", hh <= 60, f"header height={hh:.0f}px")
            # stacked layout check: form and results share the same left edge and results are below the form
            geo = mpage.evaluate("""() => {
                const f = document.getElementById('calc-form').getBoundingClientRect();
                const r = document.getElementById('results').getBoundingClientRect();
                return {formBottom: f.bottom + window.scrollY, resultsTop: r.top + window.scrollY,
                        formLeft: f.left, resultsLeft: r.left, vw: window.innerWidth};
            }""")
            ok("home mobile: calculator stacks vertically", geo["resultsTop"] >= geo["formBottom"] - 2 and abs(geo["formLeft"] - geo["resultsLeft"]) < 2,
               json.dumps(geo))
            mpage.screenshot(path=str(SHOT_DIR / "us-energy-calc-preview-home-mobile.png"), full_page=False)
            report["screenshots"].append(str(SHOT_DIR / "us-energy-calc-preview-home-mobile.png"))
            # scroll to results on mobile and capture the chart/results view
            mpage.locator("#results").scroll_into_view_if_needed()
            mpage.evaluate("window.scrollTo(0, document.getElementById('results').offsetTop - 20)")
            mpage.wait_for_timeout(300)
            mpage.screenshot(path=str(SHOT_DIR / "us-energy-calc-preview-home-mobile-results.png"), full_page=False)
            report["screenshots"].append(str(SHOT_DIR / "us-energy-calc-preview-home-mobile-results.png"))

            mpage.goto(base + "/states/maine.html", wait_until="networkidle")
            mpage.wait_for_function("window.__UEC_READY === true", timeout=5000)
            mow2 = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("Maine mobile: no horizontal overflow", mow2 <= 1, f"overflow={mow2}px")
            ok("Maine mobile: no JS errors", mpage.evaluate("window.__UEC_ERRORS") == [])
            # tables scroll inside their wrapper instead of breaking the page
            tw = mpage.evaluate("""() => {
                const el = document.querySelector('.table-scroll');
                return el ? {scrollW: el.scrollWidth, clientW: el.clientWidth, overflowX: getComputedStyle(el).overflowX} : null;
            }""")
            ok("Maine mobile: wide table scrolls inside wrapper", bool(tw) and tw["overflowX"] == "auto", json.dumps(tw))
            mpage.screenshot(path=str(SHOT_DIR / "us-energy-calc-preview-maine-mobile.png"), full_page=False)
            report["screenshots"].append(str(SHOT_DIR / "us-energy-calc-preview-maine-mobile.png"))
            mctx.close()

            browser.close()

            report["console_errors"] = console_errors + merrors
            ok("No browser console or page errors (desktop + mobile)", len(report["console_errors"]) == 0,
               "; ".join(report["console_errors"][:5]))

    finally:
        httpd.shutdown()
        httpd.server_close()
        print("Local test server stopped.")

    report["failures"] = failures
    report["passed"] = len(failures) == 0
    (ROOT / "verification_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{'ALL CHECKS PASSED' if report['passed'] else 'FAILURES: ' + str(len(failures))} — "
          f"{len(report['checks'])} checks, {len(report['screenshots'])} screenshots")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
