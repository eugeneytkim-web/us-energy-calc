#!/usr/bin/env python3
"""
End-to-end verification of the generated static site (Playwright + headless Chromium).

  python3 scripts/verify_site.py

What it does
  * static checks over every generated HTML file in dist/:
      - <title>, meta description, canonical and og:url consistency
      - JSON-LD blocks parse and contain no duplicated SITE_URL (BreadcrumbList bug regression check)
      - sitemap.xml URLs match the canonical URLs of all indexable pages
      - footer links (About, Privacy, Methodology), new pages, no stale placeholder / source text
  * serves dist/ with a temporary local HTTP server (stopped before exit)
  * loads the home page, Ohio, Maine and Texas state pages at desktop and mobile sizes
  * fails on any console error / uncaught page error / JS calculator error
  * cross-checks the in-browser calculator (including winter-bill load mode, incentives, payback, 10-year TCO)
    against the Python reference engine (scripts/calc.py)
  * exercises interactive controls (state switch, load modes, presets, installed cost + incentives,
    copy summary / shareable link restore, next-step links)
  * checks mobile layout for horizontal overflow
  * saves preview screenshots to downloads/us-energy-calc-preview-*.png

Requires: pip install playwright && python3 -m playwright install chromium
"""
from __future__ import annotations

import functools
import json
import re
import sys
import threading
import xml.etree.ElementTree as ET
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
WORKSPACE = ROOT.parent.parent
SHOT_DIR = WORKSPACE / "downloads"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calc  # noqa: E402

SITE_URL = "https://eugeneytkim-web.github.io/us-energy-calc"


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


def walk_strings(obj, key=None):
    """Yield every string value inside a JSON object (skips @context vocabulary URLs)."""
    if isinstance(obj, str):
        if key != "@context":
            yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, k)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_strings(v, key)


def url_to_dist_file(url: str) -> Path | None:
    if not url.startswith(SITE_URL):
        return None
    path = url[len(SITE_URL):]
    if path in ("", "/"):
        return DIST / "index.html"
    if path.endswith("/"):
        return DIST / path.lstrip("/") / "index.html"
    return DIST / path.lstrip("/")


def static_checks(ds: dict, ok, report: dict) -> None:
    """File-level checks across the whole generated site."""
    meta = ds["meta"]
    year = str(meta["sources"]["natural_gas"]["period"])
    elec_year = str(meta["sources"]["electricity"]["period"])
    html_files = sorted(DIST.rglob("*.html"))
    pages = [p for p in html_files if p.name != "google580ceab50d1d7b87.html"]
    verification = [p for p in html_files if p.name == "google580ceab50d1d7b87.html"]
    ok("static: site generated 57 pages (+1 Search Console verification file)",
       len(pages) == 57 and len(verification) == 1, f"pages={len(pages)}, verification={len(verification)}")
    ok("static: Search Console verification file preserved",
       bool(verification) and "google-site-verification" in verification[0].read_text(encoding="utf-8"),
       str(verification[0].relative_to(DIST)) if verification else "missing")

    titles: dict[str, str] = {}
    canonicals: dict[str, str] = {}
    problems: list[str] = []
    ld_count = 0
    breadcrumb_items = 0
    for p in pages:
        rel = p.relative_to(DIST).as_posix()
        raw = p.read_text(encoding="utf-8")
        # duplicated SITE_URL pattern regression check on raw HTML
        if "us-energy-calchttp" in raw or SITE_URL + SITE_URL in raw:
            problems.append(f"{rel}: duplicated SITE_URL in HTML")
        m_title = re.search(r"<title>(.*?)</title>", raw, re.S)
        title = m_title.group(1).strip() if m_title else ""
        if not title:
            problems.append(f"{rel}: missing/empty <title>")
        if title in titles:
            problems.append(f"{rel}: duplicate title also used by {titles[title]}")
        titles[title] = rel
        m_desc = re.search(r'<meta name="description" content="([^"]*)"', raw)
        if not m_desc or len(m_desc.group(1).strip()) < 40:
            problems.append(f"{rel}: missing/short meta description")
        m_can = re.search(r'<link rel="canonical" href="([^"]+)"', raw)
        canonical = m_can.group(1) if m_can else ""
        canonicals[rel] = canonical
        expected_path = "/" if rel == "index.html" else ("/states/" if rel == "states/index.html" else "/" + rel)
        expected_canonical = SITE_URL + expected_path
        if canonical != expected_canonical:
            problems.append(f"{rel}: canonical {canonical!r} != {expected_canonical!r}")
        m_og = re.search(r'<meta property="og:url" content="([^"]*)"', raw)
        if not m_og or m_og.group(1) != canonical:
            problems.append(f"{rel}: og:url missing or != canonical")
        if rel != "404.html":
            m_robots = re.search(r'<meta name="robots" content="([^"]*)"', raw)
            if not m_robots or "noindex" in m_robots.group(1):
                problems.append(f"{rel}: indexable page has noindex or missing robots meta")
        # JSON-LD blocks
        blocks = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', raw, re.S)
        for b in blocks:
            ld_count += 1
            try:
                obj = json.loads(b)
            except json.JSONDecodeError as exc:
                problems.append(f"{rel}: invalid JSON-LD ({exc})")
                continue
            for s in walk_strings(obj):
                if s.startswith("http"):
                    if s.count("http") != 1 or not s.startswith(SITE_URL):
                        problems.append(f"{rel}: bad JSON-LD URL {s!r}")
                    target = url_to_dist_file(s)
                    if target is not None and not target.exists():
                        problems.append(f"{rel}: JSON-LD URL points to missing file {s!r}")
            if isinstance(obj, dict) and obj.get("@type") == "BreadcrumbList":
                items = obj.get("itemListElement", [])
                breadcrumb_items += len(items)
                if not items:
                    problems.append(f"{rel}: empty BreadcrumbList")
        # footer nav links on every page
        for target_name in ("about.html", "privacy.html", "methodology.html"):
            if not re.search(r'<footer class="site-footer">.*?href="[^"]*' + re.escape(target_name) + r'"', raw, re.S):
                problems.append(f"{rel}: footer missing link to {target_name}")
        # no old placeholder or stale monthly source wording
        if "Placeholder · not active" in raw or "cta-placeholder" in raw:
            problems.append(f"{rel}: old affiliate placeholder still present")
        if "Electric Power Monthly" in raw or "5.6.A" in raw or "October 2026" in raw:
            problems.append(f"{rel}: stale electricity source/period wording present")
        # data status bar on calculator pages (home + state pages)
        if rel == "index.html" or (rel.startswith("states/") and rel != "states/index.html"):
            if 'id="data-status"' not in raw or "Next automatic update" not in raw:
                problems.append(f"{rel}: data status bar missing")
            if "annual state averages for both electricity and natural gas" not in raw:
                problems.append(f"{rel}: matched-period statement missing")
            if "dsireusa.org" not in raw or "energystar.gov" not in raw:
                problems.append(f"{rel}: official incentive links missing")
            if 'id="cooling-note"' not in raw or 'id="tco-card"' not in raw or 'id="next-steps"' not in raw:
                problems.append(f"{rel}: cooling note / TCO card / next steps missing")
            if 'id="hp-incentive"' not in raw or 'id="winter-bill"' not in raw:
                problems.append(f"{rel}: winter bill or incentive input missing")
            if 'id="payback-card"' in raw:
                problems.append(f"{rel}: old hidden payback card still present")

    ok("static: all 57 pages have unique titles, descriptions, canonical + og:url", not problems,
       "; ".join(problems[:8]))
    ok("static: JSON-LD blocks parse and carry valid single-prefix URLs", ld_count >= 60 and breadcrumb_items >= 150,
       f"json-ld blocks={ld_count}, breadcrumb items={breadcrumb_items}")
    dup_check = [f"{rel}: {c}" for rel, c in canonicals.items() if c.count("http") != 1]
    ok("static: no canonical URL contains a duplicated https prefix", not dup_check, "; ".join(dup_check[:5]))

    # State pages: title & description match the data year
    state_pages = [p for p in pages if p.parent.name == "states" and p.name != "index.html"]
    bad_state_meta = []
    for p in state_pages:
        raw = p.read_text(encoding="utf-8")
        t = re.search(r"<title>(.*?)</title>", raw).group(1)
        d = re.search(r'<meta name="description" content="([^"]*)"', raw).group(1)
        if f"({year} Annual Rates)" not in t or f"EIA {year} annual state averages" not in d:
            bad_state_meta.append(f"{p.name}: {t}")
    ok("static: all 51 state titles/descriptions use the actual data year", not bad_state_meta,
       "; ".join(bad_state_meta[:5]))

    # sitemap
    sm = DIST / "sitemap.xml"
    locs = []
    if sm.exists():
        root = ET.fromstring(sm.read_text(encoding="utf-8"))
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [e.text for e in root.findall("s:url/s:loc", ns)]
    expected_locs = {canonicals[rel] for rel in canonicals if rel != "404.html"}
    sm_problems = []
    if len(locs) != len(set(locs)):
        sm_problems.append("duplicate loc entries")
    if set(locs) != expected_locs:
        sm_problems.append(f"missing={sorted(expected_locs - set(locs))[:3]} extra={sorted(set(locs) - expected_locs)[:3]}")
    for loc in locs:
        if loc.count("http") != 1 or not loc.startswith(SITE_URL):
            sm_problems.append(f"bad loc {loc}")
        f = url_to_dist_file(loc)
        if not f or not f.exists():
            sm_problems.append(f"loc file missing {loc}")
    ok("static: sitemap.xml lists exactly the canonical URLs of all 56 indexable pages",
       len(locs) == 56 and not sm_problems, f"locs={len(locs)} " + "; ".join(sm_problems[:4]))

    # about / privacy content
    about = (DIST / "about.html").read_text(encoding="utf-8")
    privacy = (DIST / "privacy.html").read_text(encoding="utf-8")
    ok("static: about.html has independence, data, contact sections",
       all(k in about for k in ("not affiliated with", "Editorial independence", "EIA Electric Power Annual",
                                "github.com/eugeneytkim-web/us-energy-calc/issues")))
    ok("static: privacy.html states no cookies / no analytics / no data collection",
       all(k in privacy for k in ("no cookies", "no analytics", "GitHub Pages", "Last updated", "do not collect")))

    report["static"] = {"pages": len(pages), "html_files": len(html_files), "json_ld_blocks": ld_count,
                        "breadcrumb_items": breadcrumb_items, "sitemap_locs": len(locs)}
    return None


def main() -> int:
    from playwright.sync_api import sync_playwright

    ds = calc.load_dataset()
    states = {s["postal"]: s for s in ds["states"]}
    us = ds["us_summary"]
    year = str(ds["meta"]["sources"]["natural_gas"]["period"])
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

    static_checks(ds, ok, report)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # ---------------------------------------------------------------- desktop
            ctx = browser.new_context(viewport={"width": 1366, "height": 1100}, device_scale_factor=1,
                                      permissions=["clipboard-read", "clipboard-write"])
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
            ok("home title carries the data year", f"({year} Data)" in page.title(), page.title())
            strip = page.inner_text("#source-strip")
            ok("home source strip shows matched annual period + next update",
               f"EIA {year} annual" in strip and "Next update" in strip, strip.replace("\n", " | "))
            status = page.inner_text("#data-status")
            ok("home data status bar shows last checked + next automatic update",
               "Last checked" in status and "Next automatic update" in status and "monthly on the 1st" in status
               and "annual state averages for both electricity and natural gas" in status,
               status.replace("\n", " | ")[:240])
            verdict = page.inner_text("#verdict-title")
            ok("home verdict rendered", "$" in verdict, verdict)
            hp_home = page.inner_text("#res-hp-annual")
            gas_home = page.inner_text("#res-gas-annual")
            ok("home results populated", hp_home.startswith("$") and gas_home.startswith("$"), f"{hp_home} vs {gas_home}")
            ow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("home desktop: no horizontal overflow", ow <= 1, f"overflow={ow}px")
            shot = SHOT_DIR / "us-energy-calc-preview-home-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- cross-check JS engine against Python engine (home page context)
            us_load = calc.heating_load_mmbtu(2000, 0.28, us["hdd_mean"])
            scen = [
                ("default-US+incentive", {"loadMmbtu": us_load, "elecPerKwh": us["elec_cents_kwh"] / 100,
                                          "gasPerTherm": us["gas_usd_therm"], "hspf2": 8.5, "afuePct": 80,
                                          "auxShare": 0, "installedCostDiff": 4000, "heatPumpIncentive": 1500}),
                ("cold-climate", {"loadMmbtu": 104.3, "elecPerKwh": 0.2769, "gasPerTherm": 1.8621,
                                  "hspf2": 9.5, "afuePct": 95, "auxShare": 0.05,
                                  "installedCostDiff": 6000, "heatPumpIncentive": 2000}),
                ("expensive-elec", {"loadMmbtu": 37.8, "elecPerKwh": 0.3135, "gasPerTherm": 2.0318,
                                    "hspf2": 7.5, "afuePct": 80, "auxShare": 0.15,
                                    "installedCostDiff": None, "heatPumpIncentive": 0}),
                ("incentive-exceeds-cost", {"loadMmbtu": 60, "elecPerKwh": 0.10, "gasPerTherm": 2.00,
                                            "hspf2": 9.0, "afuePct": 80, "auxShare": 0,
                                            "installedCostDiff": 1000, "heatPumpIncentive": 2500}),
            ]
            for name, inp in scen:
                js = page.evaluate("(i) => window.UECCalc.compute(i)", inp)
                py = calc.compute(inp["loadMmbtu"], inp["elecPerKwh"], inp["gasPerTherm"], inp["hspf2"], inp["afuePct"],
                                  inp["auxShare"], inp["installedCostDiff"], 10, inp["heatPumpIncentive"])
                pairs = [("hpAnnual", py["hp_annual"]), ("gasAnnual", py["gas_annual"]),
                         ("annualDiff", py["annual_diff"]), ("breakevenRatio", py["breakeven_ratio"]),
                         ("co2HpKg", py["co2_hp_kg"]), ("co2GasKg", py["co2_gas_kg"]),
                         ("netUpfrontCost", py["net_upfront_cost"]), ("tcoHp10", py["tco_hp_10"]),
                         ("tcoGas10", py["tco_gas_10"]), ("tcoDiff", py["tco_diff"]),
                         ("paybackYears", py["payback_years"]), ("netAfterInstall", py["net_after_install"])]
                max_rel = 0.0
                for k, v in pairs:
                    jv = js[k]
                    if v is None or jv is None:
                        if (v is None) != (jv is None):
                            max_rel = float("inf")
                        continue
                    max_rel = max(max_rel, abs(jv - v) / max(abs(v), 1e-9))
                same_flag = (js["cheaper"] == py["cheaper"] and js["tcoWinner"] == py["tco_winner"]
                             and abs(js["heatPumpIncentive"] - py["heat_pump_incentive"]) < 1e-12)
                report["cross_check"].append({"scenario": name, "max_rel_diff": max_rel,
                                              "cheaper_js": js["cheaper"], "cheaper_py": py["cheaper"],
                                              "tco_winner": js["tcoWinner"], "payback_js": js["paybackYears"]})
                ok(f"JS/Python cross-check: {name}", max_rel < 1e-9 and same_flag,
                   f"max_rel_diff={max_rel:.2e}, cheaper={js['cheaper']}, tco={js['tcoWinner']}")

            for name, bill, months, gas_p, afue in [("example", 150, 6, 1.50, 80),
                                                    ("cold-home", 240, 7, 1.8891, 95),
                                                    ("tiny", 0, 6, 1.50, 80)]:
                js_v = page.evaluate("(a) => window.UECCalc.loadFromWinterBill(a[0], a[1], a[2], a[3])",
                                     [bill, months, gas_p, afue])
                py_v = calc.load_from_winter_bill(bill, months, gas_p, afue)
                rel = abs(js_v - py_v) / max(abs(py_v), 1e-9)
                ok(f"JS/Python cross-check: winter bill load ({name})", rel < 1e-12,
                   f"js={js_v:.6f} py={py_v:.6f}")

            # --- Maine state page
            page.goto(base + "/states/maine.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            ok("Maine page: state preset applied",
               page.input_value("#state") == "ME" and page.input_value("#elec-price") == "0.2769",
               f"state={page.input_value('#state')} elec={page.input_value('#elec-price')} "
               f"gas={page.input_value('#gas-price')} hdd={page.input_value('#hdd')}")
            ok("Maine page: HDD preset from NOAA", page.input_value("#hdd") == "7758", page.input_value("#hdd"))
            expected_me = calc.compute_for_state(states["ME"])
            me_hp = page.inner_text("#res-hp-annual")
            me_gas = page.inner_text("#res-gas-annual")
            ok("Maine page: results match Python engine",
               me_hp == f"${expected_me['hp_annual']:,.0f}" and me_gas == f"${expected_me['gas_annual']:,.0f}",
               f"{me_hp} vs {me_gas} (python {expected_me['hp_annual']:.2f} / {expected_me['gas_annual']:.2f})")
            ok("Maine page: verdict says gas cheaper", "Gas furnace" in page.inner_text("#verdict-title"),
               page.inner_text("#verdict-title"))
            ok("Maine page: title uses actual data year", f"({year} Annual Rates)" in page.title(), page.title())
            ok("Maine page: no JS errors", page.evaluate("window.__UEC_ERRORS") == [],
               str(page.evaluate("window.__UEC_ERRORS")))
            ow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("Maine desktop: no horizontal overflow", ow <= 1, f"overflow={ow}px")
            ok("TCO card is visible by default (no need to open Advanced)",
               page.is_visible("#tco-card") and page.is_visible("#install-diff") and page.is_visible("#hp-incentive"))
            ok("default TCO card (no upfront cost entered) prompts for upfront cost",
               "Not entered" in page.inner_text("#tco-upfront") and "operating only" in page.inner_text("#tco-hp"),
               page.inner_text("#tco-hp"))
            shot = SHOT_DIR / "us-energy-calc-preview-maine-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- interactions on Maine page
            page.select_option("#state", "TX")
            tx_elec = page.input_value("#elec-price")
            tx_hdd = page.input_value("#hdd")
            report["interactions"].append({"action": "state -> TX", "elec": tx_elec, "hdd": tx_hdd,
                                           "verdict": page.inner_text("#verdict-title")})
            ok("State switch to TX updates rates & HDD", tx_elec == "0.1540" and tx_hdd == "1818",
               f"elec={tx_elec}, hdd={tx_hdd}")
            exp_tx = calc.compute_for_state(states["TX"])
            ok("TX results match Python",
               page.inner_text("#res-hp-annual") == f"${exp_tx['hp_annual']:,.0f}" and
               page.inner_text("#res-gas-annual") == f"${exp_tx['gas_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')}")

            page.select_option("#hp-preset", "9.5")
            ok("HP preset 9.5 sets HSPF2", page.input_value("#hspf2") == "9.5", page.input_value("#hspf2"))
            page.select_option("#afue-preset", "95")
            ok("AFUE preset 95 sets AFUE", page.input_value("#afue") == "95", page.input_value("#afue"))
            page.fill("#hspf2", "10.2")
            ok("Editing HSPF2 switches preset to custom", page.input_value("#hp-preset") == "custom",
               page.input_value("#hp-preset"))

            # direct load mode
            page.locator('label:has(input[name="loadmode"][value="direct"])').click()
            ok("Direct load mode shows direct field", page.is_visible("#load-direct") and not page.is_visible("#sqft")
               and not page.is_visible("#winter-bill"))
            page.fill("#load-direct", "")
            ok("Direct load empty: empty-state prompt shown, result cards hidden",
               page.is_visible("#results-empty")
               and "Enter your annual heating load above" in page.inner_text("#results-empty-title")
               and not page.is_visible("#results-body") and not page.is_visible("#res-hp-annual")
               and not page.is_visible("#copy-summary-btn"),
               f"empty={page.is_visible('#results-empty')} body={page.is_visible('#results-body')}")
            direct_empty_text = page.evaluate("document.getElementById('results').innerText")
            ok("Direct load empty: no $0 / 0 kg values exposed",
               "$0" not in direct_empty_text and "0 kg" not in direct_empty_text, direct_empty_text[:160])
            page.fill("#load-direct", "80")
            ok("Direct load restores results once a valid value is entered",
               not page.is_visible("#results-empty") and page.is_visible("#results-body")
               and page.inner_text("#res-hp-annual").startswith("$"),
               page.inner_text("#res-hp-annual"))
            direct_load = page.inner_text("#load-display")
            ok("Direct load applied", direct_load.startswith("80.0 MMBtu"), direct_load)

            # winter gas bill mode
            page.locator('label:has(input[name="loadmode"][value="bill"])').click()
            ok("Winter bill mode shows bill fields",
               page.is_visible("#winter-bill") and page.is_visible("#bill-months") and not page.is_visible("#sqft")
               and not page.is_visible("#load-direct"))
            # empty winter bill: hide $0 / 0 kg / 0 MMBtu results and show a clear prompt
            ok("Winter bill empty: prompt shown and result cards hidden",
               page.is_visible("#results-empty")
               and "Enter your average monthly winter gas bill above to calculate your home's heating cost."
               in page.inner_text("#results-empty-title")
               and not page.is_visible("#results-body") and not page.is_visible("#res-hp-annual")
               and not page.is_visible("#verdict") and not page.is_visible("#tco-card")
               and not page.is_visible("#co2-hp") and not page.is_visible("#copy-summary-btn"),
               f"empty={page.is_visible('#results-empty')} body={page.is_visible('#results-body')} "
               f"prompt={page.inner_text('#results-empty-title')!r}")
            bill_empty_text = page.evaluate("document.getElementById('results').innerText")
            ok("Winter bill empty: visible results expose no $0, 0 kg or 0 MMBtu values",
               "$0" not in bill_empty_text and "0 kg" not in bill_empty_text
               and "0 MMBtu" not in bill_empty_text and "—" not in bill_empty_text,
               bill_empty_text.replace("\n", " | ")[:200])
            ok("Winter bill empty: copy summary is disabled and refuses to build a $0 summary",
               page.evaluate("document.getElementById('copy-summary-btn').disabled === true")
               and page.evaluate("window.UEC_APP.buildSummaryText().startsWith('Enter your average monthly winter gas bill above')")
               and "$0" not in page.evaluate("window.UEC_APP.buildSummaryText()"))
            page.fill("#winter-bill", "0")
            ok("Winter bill set to 0: prompt stays and results stay hidden",
               page.is_visible("#results-empty") and not page.is_visible("#results-body")
               and "winter gas bill" in page.inner_text("#results-empty-title"))
            page.fill("#winter-bill", "150")
            page.fill("#bill-months", "6")
            ok("Winter bill valid amount: results restored immediately",
               not page.is_visible("#results-empty") and page.is_visible("#results-body")
               and page.inner_text("#res-hp-annual").startswith("$")
               and "$0" not in page.inner_text("#res-hp-annual")
               and not page.evaluate("document.getElementById('copy-summary-btn').disabled"),
               page.inner_text("#res-hp-annual"))
            txg = states["TX"]
            exp_load = calc.load_from_winter_bill(150, 6, txg["gas_usd_therm"], 95.0)
            exp_bill = calc.compute(exp_load, txg["elec_cents_kwh"] / 100, txg["gas_usd_therm"], 10.2, 95.0, 0.0)
            bill_load_text = page.inner_text("#load-display")
            ok("Winter bill mode computes the documented load formula",
               bill_load_text.startswith(f"{exp_load:,.1f} MMBtu") and "winter gas bill" in bill_load_text,
               f"{bill_load_text} (python {exp_load:.4f} MMBtu)")
            ok("Winter bill mode results match Python",
               page.inner_text("#res-hp-annual") == f"${exp_bill['hp_annual']:,.0f}" and
               page.inner_text("#res-gas-annual") == f"${exp_bill['gas_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')}")
            ok("Winter bill assumption line explains the formula",
               "winter gas bill" in page.inner_text("#assumptions-list").lower()
               and "0.1 MMBtu/therm" in page.inner_text("#assumptions-list"))
            report["interactions"].append({"action": "bill mode", "load_text": bill_load_text,
                                           "hp": page.inner_text("#res-hp-annual"),
                                           "gas": page.inner_text("#res-gas-annual")})

            # installed cost + incentives -> TCO & payback (fields are in the main form)
            page.fill("#install-diff", "6000")
            page.fill("#hp-incentive", "2500")
            exp_tco = calc.compute(exp_load, txg["elec_cents_kwh"] / 100, txg["gas_usd_therm"], 10.2, 95.0, 0.0,
                                   installed_cost_diff=6000.0, years=10, heat_pump_incentive=2500.0)
            ok("TCO: net upfront cost = premium − incentive",
               page.inner_text("#tco-net") == "$3,500" and page.inner_text("#tco-upfront") == "$6,000"
               and page.inner_text("#tco-incentive") == "− $2,500",
               f"{page.inner_text('#tco-upfront')} / {page.inner_text('#tco-incentive')} / {page.inner_text('#tco-net')}")
            ok("TCO: 10-year TCO values match Python (net upfront + 10 yrs operating)",
               page.inner_text("#tco-hp") == f"${exp_tco['tco_hp_10']:,.0f}" and
               page.inner_text("#tco-gas") == f"${exp_tco['tco_gas_10']:,.0f}",
               f"{page.inner_text('#tco-hp')} vs {page.inner_text('#tco-gas')} "
               f"(python {exp_tco['tco_hp_10']:.2f} / {exp_tco['tco_gas_10']:.2f})")
            if exp_tco["payback_years"] is not None:
                ok("TCO: simple payback matches Python",
                   page.inner_text("#tco-payback") == f"{exp_tco['payback_years']:,.1f} years",
                   f"{page.inner_text('#tco-payback')} vs {exp_tco['payback_years']:.3f}")
            else:
                ok("TCO: no payback shown when heat pump costs more to run",
                   "None" in page.inner_text("#tco-payback"), page.inner_text("#tco-payback"))
            report["interactions"].append({"action": "TCO + incentives", "net": page.inner_text("#tco-net"),
                                           "tco_hp": page.inner_text("#tco-hp"), "tco_gas": page.inner_text("#tco-gas"),
                                           "tco_diff": page.inner_text("#tco-diff"),
                                           "payback": page.inner_text("#tco-payback")})

            # cooling note + next steps
            ok("Cooling value reference box present",
               page.is_visible("#cooling-note") and "Cooling value is not included" in page.inner_text("#cooling-note"))
            ns_text = page.inner_text("#next-steps")
            ok("Next steps block present with official incentive links",
               page.is_visible("#next-steps") and "DSIRE" in ns_text and "ENERGY STAR" in ns_text
               and "No quote partner is connected" in ns_text and "never change the calculated results" in ns_text,
               ns_text.replace("\n", " | ")[:220])
            ext_links = page.evaluate("""() => [...document.querySelectorAll('#next-steps a[href^="https://"]')]
                .map(a => ({href: a.href, target: a.target, rel: a.rel}))""")
            ok("Official incentive links open in new tab with noopener",
               any("dsireusa.org" in l["href"] for l in ext_links)
               and any("energystar.gov" in l["href"] for l in ext_links)
               and all(l["target"] == "_blank" and "noopener" in l["rel"] for l in ext_links),
               json.dumps(ext_links))

            # copy summary + share link
            page.click("#copy-summary-btn")
            page.wait_for_function("document.getElementById('copy-status').textContent.length > 0", timeout=3000)
            copy_status = page.inner_text("#copy-status")
            share_url = page.evaluate("window.UEC_APP.buildShareUrl()")
            summary_text = page.evaluate("window.UEC_APP.buildSummaryText()")
            q = parse_qs(urlparse(share_url).query)
            ok("Copy summary button reports success", "Copied" in copy_status, copy_status)
            ok("Share URL encodes current inputs",
               q.get("state") == ["TX"] and q.get("mode") == ["bill"] and q.get("bill") == ["150"]
               and q.get("months") == ["6"] and q.get("hspf2") == ["10.2"] and q.get("afue") == ["95"]
               and q.get("install") == ["6000"] and q.get("incentive") == ["2500"],
               share_url)
            ok("Summary text contains results, link and data note",
               "Annual heating load" in summary_text and "10-year TCO" in summary_text
               and "Link: http" in summary_text and f"EIA {year}" in summary_text,
               summary_text.replace("\n", " | ")[:240])
            try:
                clip = page.evaluate("navigator.clipboard.readText()")
            except Exception as exc:  # noqa: BLE001
                clip = f"<unreadable: {exc}>"
            ok("Clipboard contains the summary + link", clip.startswith("Heat pump vs. gas furnace") and "Link: http" in clip,
               clip[:120].replace("\n", " | "))
            report["interactions"].append({"action": "copy summary", "status": copy_status, "share_url": share_url})

            # share link restores the same calculator state
            page.goto(share_url, wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            ok("Share link reopens the calculator with the same inputs",
               page.input_value("#state") == "TX" and page.input_value("#elec-price") == "0.154"
               and page.input_value("#winter-bill") == "150" and page.input_value("#bill-months") == "6"
               and page.input_value("#hspf2") == "10.2" and page.input_value("#afue") == "95"
               and page.input_value("#install-diff") == "6000" and page.input_value("#hp-incentive") == "2500"
               and page.is_visible("#winter-bill") and not page.is_visible("#sqft"),
               f"state={page.input_value('#state')} elec={page.input_value('#elec-price')} "
               f"bill={page.input_value('#winter-bill')} install={page.input_value('#install-diff')} "
               f"incentive={page.input_value('#hp-incentive')} hspf2={page.input_value('#hspf2')}")
            ok("Share link reproduces the same results",
               page.inner_text("#res-hp-annual") == f"${exp_bill['hp_annual']:,.0f}" and
               page.inner_text("#tco-hp") == f"${exp_tco['tco_hp_10']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} / tco {page.inner_text('#tco-hp')}")
            ok("Share link produces no JS errors", page.evaluate("window.__UEC_ERRORS") == [],
               str(page.evaluate("window.__UEC_ERRORS")))

            # --- Ohio page (screenshot target)
            page.goto(base + "/states/ohio.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            exp_oh = calc.compute_for_state(states["OH"])
            ok("Ohio page: preset & results match Python",
               page.input_value("#state") == "OH" and
               page.inner_text("#res-hp-annual") == f"${exp_oh['hp_annual']:,.0f}" and
               page.inner_text("#res-gas-annual") == f"${exp_oh['gas_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')} · "
               f"{page.inner_text('#verdict-title')}")
            ok("Ohio page: no JS errors", page.evaluate("window.__UEC_ERRORS") == [])
            shot = SHOT_DIR / "us-energy-calc-preview-ohio-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- Texas page
            page.goto(base + "/states/texas.html", wait_until="networkidle")
            page.wait_for_function("window.__UEC_READY === true", timeout=5000)
            ok("Texas page: preset & results",
               page.input_value("#state") == "TX" and
               page.inner_text("#res-hp-annual") == f"${exp_tx['hp_annual']:,.0f}",
               f"{page.inner_text('#res-hp-annual')} vs {page.inner_text('#res-gas-annual')} · "
               f"{page.inner_text('#verdict-title')}")
            ok("Texas page: verdict says heat pump cheaper", "Heat pump" in page.inner_text("#verdict-title"),
               page.inner_text("#verdict-title"))
            ok("Texas page: no JS errors", page.evaluate("window.__UEC_ERRORS") == [])
            shot = SHOT_DIR / "us-energy-calc-preview-texas-desktop.png"
            page.screenshot(path=str(shot), full_page=False)
            report["screenshots"].append(str(shot))

            # --- methodology page
            page.goto(base + "/methodology.html", wait_until="networkidle")
            ok("Methodology page loads", "Methodology" in page.title(), page.title())
            ok("Methodology lists update log rows", page.locator("table.update-log tbody tr").count() >= 1)
            meth_text = page.inner_text("main")
            ok("Methodology explains matched annual period + winter bill formula + TCO/payback",
               "Same period for both fuels" in meth_text and "Annual heating load from a winter gas bill" in meth_text
               and "Installed cost, incentives, payback and 10-year TCO" in meth_text
               and "Next automatic update" in meth_text)

            # --- states index page
            page.goto(base + "/states/index.html", wait_until="networkidle")
            ok("States index lists 51 states", page.locator("table.data tbody tr").count() == 51,
               str(page.locator("table.data tbody tr").count()))

            # --- about & privacy pages
            for pth, needle, label in [("/about.html", "About this calculator", "About"),
                                       ("/privacy.html", "Privacy policy", "Privacy")]:
                resp = page.goto(base + pth, wait_until="networkidle")
                ok(f"{label} page returns 200 and renders", resp is not None and resp.status == 200
                   and needle in page.inner_text("h1"), f"status={resp.status if resp else None}")
                ok(f"{label} page has no JS errors", page.evaluate("window.__UEC_ERRORS") == [],
                   str(page.evaluate("window.__UEC_ERRORS")))
            ok("Footer links on home point to About and Privacy",
               page.goto(base + "/index.html", wait_until="domcontentloaded") is not None
               and page.locator('footer a[href="about.html"]').count() == 1
               and page.locator('footer a[href="privacy.html"]').count() == 1)

            # --- internal link check on all pages (headless DOM)
            bad_links = page.evaluate("""async () => {
                const pages = ['/index.html', '/states/index.html', '/methodology.html', '/about.html', '/privacy.html',
                               '/states/ohio.html', '/states/maine.html', '/states/texas.html', '/states/hawaii.html',
                               '/states/district-of-columbia.html', '/states/alaska.html'];
                const bad = [];
                for (const p of pages) {
                    const res = await fetch(p);
                    if (!res.ok) { bad.push(p + ' (page ' + res.status + ')'); continue; }
                    const html = await res.text();
                    const doc = new DOMParser().parseFromString(html, 'text/html');
                    const links = [...doc.querySelectorAll('a[href]')].map(a => a.getAttribute('href'));
                    for (const href of links) {
                        if (!href || href.startsWith('#') || href.startsWith('http') || href.startsWith('mailto:')) continue;
                        const url = new URL(href, location.origin + p);
                        url.hash = '';
                        const r = await fetch(url.href, {method: 'HEAD'});
                        if (!r.ok) bad.push(p + ' -> ' + href + ' (' + r.status + ')');
                    }
                }
                return bad;
            }""")
            ok("Internal links resolve (sampled pages incl. about/privacy)", len(bad_links) == 0,
               "; ".join(bad_links[:5]))

            ctx.close()

            # ---------------------------------------------------------------- mobile
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                       is_mobile=True, has_touch=True)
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
            geo = mpage.evaluate("""() => {
                const f = document.getElementById('calc-form').getBoundingClientRect();
                const r = document.getElementById('results').getBoundingClientRect();
                const s = document.querySelector('.segmented-3').getBoundingClientRect();
                return {formBottom: f.bottom + window.scrollY, resultsTop: r.top + window.scrollY,
                        formLeft: f.left, resultsLeft: r.left, segRight: s.right, formRight: f.right};
            }""")
            ok("home mobile: calculator stacks vertically",
               geo["resultsTop"] >= geo["formBottom"] - 2 and abs(geo["formLeft"] - geo["resultsLeft"]) < 2,
               json.dumps(geo))
            ok("home mobile: 3-way load selector fits inside the form", geo["segRight"] <= geo["formRight"] + 1,
               f"segRight={geo['segRight']:.1f} formRight={geo['formRight']:.1f}")
            mpage.screenshot(path=str(SHOT_DIR / "us-energy-calc-preview-home-mobile.png"), full_page=False)
            report["screenshots"].append(str(SHOT_DIR / "us-energy-calc-preview-home-mobile.png"))
            mpage.locator("#results").scroll_into_view_if_needed()
            mpage.evaluate("window.scrollTo(0, document.getElementById('results').offsetTop - 20)")
            mpage.wait_for_timeout(300)
            mpage.screenshot(path=str(SHOT_DIR / "us-energy-calc-preview-home-mobile-results.png"), full_page=False)
            report["screenshots"].append(str(SHOT_DIR / "us-energy-calc-preview-home-mobile-results.png"))
            # mobile bill mode interaction
            mpage.evaluate("window.scrollTo(0, 0)")
            mpage.locator('label:has(input[name="loadmode"][value="bill"])').scroll_into_view_if_needed()
            mpage.locator('label:has(input[name="loadmode"][value="bill"])').click()
            mpage.fill("#winter-bill", "120")
            mow3 = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("home mobile: winter bill mode has no overflow", mow3 <= 1 and "MMBtu" in mpage.inner_text("#load-display"),
               f"overflow={mow3}px, load={mpage.inner_text('#load-display')}")

            mpage.goto(base + "/states/maine.html", wait_until="networkidle")
            mpage.wait_for_function("window.__UEC_READY === true", timeout=5000)
            mow2 = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            ok("Maine mobile: no horizontal overflow", mow2 <= 1, f"overflow={mow2}px")
            ok("Maine mobile: no JS errors", mpage.evaluate("window.__UEC_ERRORS") == [])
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
