#!/usr/bin/env python3
"""
Static site generator for the Heat Pump vs Gas Furnace calculator.

Reads data/state_rates.json (produced by scripts/fetch_eia_rates.py) and writes a complete,
dependency-free static site to dist/ that can be deployed as-is to Cloudflare Pages or GitHub Pages.

  python3 scripts/build_site.py
  SITE_URL=https://your-domain.com python3 scripts/build_site.py

Python standard library only.
"""
from __future__ import annotations

import html
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "state_rates.json"
UPDATE_LOG = ROOT / "data" / "update_log.jsonl"
ASSETS_DIR = ROOT / "site_assets"
DIST_DIR = ROOT / "dist"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calc  # noqa: E402

SITE_URL = (os.environ.get("SITE_URL") or "https://eugeneytkim-web.github.io/us-energy-calc").rstrip("/")
# Path prefix the site is served under (e.g. "/us-energy-calc/"), used only where an
# absolute path is needed (the 404 page can be shown at any missing URL depth).
BASE_PATH = urlsplit(SITE_URL).path.rstrip("/") + "/"
SITE_NAME = "Heat Pump vs Gas Furnace Calculator"

# --------------------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------------------
def esc(s) -> str:
    return html.escape(str(s), quote=True)


def money(v, digits=0) -> str:
    return "$" + f"{v:,.{digits}f}"


def money_smart(v) -> str:
    """Two decimals for tiny amounts (e.g. Hawaii's negligible heating cost)."""
    return money(v, 2) if abs(v) < 100 else money(v, 0)


def num(v, digits=0) -> str:
    return f"{v:,.{digits}f}"


def pct(v, digits=0) -> str:
    return f"{v:,.{digits}f}%"


def json_ld(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1).replace("</", "<\\/")


# --------------------------------------------------------------------------------------
# Dataset helpers
# --------------------------------------------------------------------------------------
def compact_states(ds: dict) -> dict:
    """Small dataset embedded into every page for the JS calculator."""
    return {
        "states": [
            {
                "postal": s["postal"], "name": s["name"], "slug": s["slug"],
                "elec_cents_kwh": s["elec_cents_kwh"], "gas_usd_therm": s["gas_usd_therm"],
                "gas_usd_mcf": s["gas_usd_mcf"], "hdd": s["hdd"],
            }
            for s in ds["states"]
        ],
        "us": {
            "elec_cents_kwh": ds["us_summary"]["elec_cents_kwh"],
            "gas_usd_therm": ds["us_summary"]["gas_usd_therm"],
            "gas_usd_mcf": ds["us_summary"]["gas_usd_mcf"],
            "hdd": ds["us_summary"]["hdd_mean"],
        },
    }


def meta_dates(ds: dict) -> dict:
    m = ds["meta"]["sources"]
    fetched = ds["meta"]["fetched_at"]
    dt = datetime.strptime(fetched, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return {
        "fetched_iso": fetched,
        "fetched_date": dt.strftime("%B %-d, %Y") if os.name != "nt" else dt.strftime("%B %d, %Y"),
        "elec_period": m["electricity"]["period"],
        "elec_period_label": month_label(m["electricity"]["period"]),
        "elec_prev_label": month_label(m["electricity"].get("prev_period") or ""),
        "elec_release": m["electricity"].get("release_date"),
        "gas_period": m["natural_gas"]["period"],
        "gas_release": m["natural_gas"].get("release_date"),
        "hdd_period": m["hdd"]["period"],
    }


def month_label(period: str) -> str:
    names = ["January", "February", "March", "April", "May", "June", "July", "August",
             "September", "October", "November", "December"]
    try:
        y, m = period.split("-")
        return f"{names[int(m) - 1]} {y}"
    except Exception:
        return period


# --------------------------------------------------------------------------------------
# Shared shells
# --------------------------------------------------------------------------------------
def page_head(title: str, description: str, canonical_path: str, root: str,
              ld_blocks: list | None = None, noindex: bool = False) -> str:
    canonical = SITE_URL + canonical_path
    ld = ""
    for block in (ld_blocks or []):
        ld += f'\n<script type="application/ld+json">\n{json_ld(block)}\n</script>'
    robots = '<meta name="robots" content="noindex">' if noindex else '<meta name="robots" content="index,follow">'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
{robots}
<meta name="theme-color" content="#12253a">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<meta name="twitter:card" content="summary">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{root}assets/style.css">{ld}
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
"""


def site_header(root: str, current: str) -> str:
    def cls(name: str) -> str:
        return ' aria-current="page"' if current == name else ""

    return f"""<header class="site-header">
  <div class="wrap">
    <a class="brand" href="{root}index.html" aria-label="Heat Pump vs. Gas Furnace Calculator — home">
      <span class="brand-mark" aria-hidden="true">HP</span>
      <span class="brand-full">Heat Pump vs. Gas Furnace<small>Independent heating cost calculator</small></span>
      <span class="brand-short" aria-hidden="true">HP vs. Gas</span>
    </a>
    <nav class="site-nav" aria-label="Primary">
      <a href="{root}index.html"{cls("home")}>Calculator</a>
      <a href="{root}states/index.html"{cls("states")}>By state</a>
      <a href="{root}methodology.html"{cls("methodology")}>Methodology</a>
    </nav>
  </div>
</header>
"""


def site_footer(root: str, dates: dict) -> str:
    return f"""<footer class="site-footer">
  <div class="wrap">
    <p>{esc(SITE_NAME)} — data from the U.S. Energy Information Administration (EIA) and NOAA NCEI.
    Last checked {esc(dates["fetched_date"])}. Educational estimates only, not a quote or professional advice.</p>
    <nav aria-label="Footer">
      <a href="{root}index.html">Calculator</a>
      <a href="{root}states/index.html">By state</a>
      <a href="{root}methodology.html">Methodology &amp; sources</a>
    </nav>
  </div>
</footer>
<script src="{root}assets/calc-core.js"></script>
<script src="{root}assets/app.js"></script>
</body>
</html>
"""


# --------------------------------------------------------------------------------------
# Calculator markup
# --------------------------------------------------------------------------------------
def calculator_section(root: str, preset_postal: str, compact: dict) -> str:
    data_json = json.dumps(compact, ensure_ascii=False).replace("</", "<\\/")
    preset_attr = preset_postal or ""
    return f"""<section class="calc-section" id="calculator-section" aria-label="Calculator">
  <div class="wrap">
    <div class="calc-grid" id="calculator" data-root="{root}" data-preset-state="{esc(preset_attr)}">
      <form class="panel" id="calc-form" novalidate aria-label="Heating cost inputs" onsubmit="return false">
        <h2>Your inputs</h2>
        <p class="panel-sub">Defaults use state average rates from the U.S. EIA. Change any value to match your home.</p>

        <fieldset>
          <div class="field">
            <label for="state">State</label>
            <select id="state" name="state"></select>
            <span class="hint" id="rate-hint">State average residential electricity and natural gas prices.</span>
          </div>
          <div class="field-row">
            <div class="field">
              <label for="elec-price">Electricity <span class="req">($/kWh)</span></label>
              <input type="number" id="elec-price" name="elec-price" min="0.01" max="2" step="0.0001" value="0.1864" inputmode="decimal">
            </div>
            <div class="field">
              <label for="gas-price">Natural gas <span class="req">($/therm)</span></label>
              <input type="number" id="gas-price" name="gas-price" min="0.1" max="20" step="0.0001" value="1.4687" inputmode="decimal">
            </div>
          </div>
        </fieldset>

        <fieldset>
          <div class="fieldset-title">Annual heating load</div>
          <div class="field">
            <div class="segmented" role="radiogroup" aria-label="How to specify the heating load">
              <label><input type="radio" name="loadmode" value="estimate" checked> Home size &amp; climate</label>
              <label><input type="radio" name="loadmode" value="direct"> Enter load (MMBtu)</label>
            </div>
          </div>
          <div id="estimate-fields">
            <div class="field-row">
              <div class="field">
                <label for="sqft">Heated floor area (sq ft)</label>
                <input type="number" id="sqft" name="sqft" min="200" max="20000" step="50" value="2000" inputmode="numeric">
              </div>
              <div class="field">
                <label for="hdd">Heating degree days (HDD)</label>
                <input type="number" id="hdd" name="hdd" min="0" max="15000" step="10" value="5190" inputmode="numeric">
              </div>
            </div>
            <div class="field">
              <label for="insulation">Insulation and air sealing</label>
              <select id="insulation" name="insulation">
                <option value="well">Well insulated (newer, tight home)</option>
                <option value="average" selected>Average (typical existing home)</option>
                <option value="poor">Poorly insulated (older, leaky home)</option>
              </select>
              <span class="hint">Sets the estimated heat-loss coefficient: 0.20 / 0.28 / 0.40 Btu per hour per °F per sq ft. The HDD default is the state's NOAA 1991–2020 normals.</span>
            </div>
          </div>
          <div id="direct-fields" class="hidden">
            <div class="field">
              <label for="load-direct">Annual heating load (MMBtu)</label>
              <input type="number" id="load-direct" name="load-direct" min="0" max="600" step="1" value="60" inputmode="numeric">
              <span class="hint">From your last 12 months of fuel bills or an energy audit. 1 MMBtu = 10 therms = 293 kWh.</span>
            </div>
          </div>
        </fieldset>

        <fieldset>
          <div class="fieldset-title">Equipment efficiency</div>
          <div class="field-row">
            <div class="field">
              <label for="hp-preset">Heat pump type</label>
              <select id="hp-preset" name="hp-preset">
                <option value="8.5" selected>Standard heat pump — HSPF2 8.5</option>
                <option value="9.5">Cold-climate heat pump — HSPF2 9.5</option>
                <option value="7.5">Older / entry-level — HSPF2 7.5</option>
                <option value="custom">Custom</option>
              </select>
            </div>
            <div class="field">
              <label for="hspf2">HSPF2</label>
              <input type="number" id="hspf2" name="hspf2" min="5" max="14" step="0.1" value="8.5" inputmode="decimal">
            </div>
          </div>
          <div class="field-row">
            <div class="field">
              <label for="afue-preset">Gas furnace type</label>
              <select id="afue-preset" name="afue-preset">
                <option value="80" selected>Standard furnace — 80% AFUE</option>
                <option value="95">High-efficiency condensing — 95% AFUE</option>
                <option value="custom">Custom</option>
              </select>
            </div>
            <div class="field">
              <label for="afue">AFUE (%)</label>
              <input type="number" id="afue" name="afue" min="50" max="100" step="1" value="80" inputmode="decimal">
            </div>
          </div>
        </fieldset>

        <details class="advanced">
          <summary>Advanced options (backup heat, installed cost)</summary>
          <div class="adv-body">
            <div class="field">
              <label for="aux-share">Resistance backup heat share (%)</label>
              <input type="number" id="aux-share" name="aux-share" min="0" max="50" step="1" value="0" inputmode="decimal">
              <span class="hint">Share of the annual heating load met by electric resistance backup heat (COP 1). Standard units in cold climates often cover 5–15%; cold-climate units usually under 5%. Default 0%.</span>
            </div>
            <div class="field">
              <label for="install-diff">Installed cost difference ($, heat pump minus gas furnace)</label>
              <input type="number" id="install-diff" name="install-diff" min="0" step="100" value="" placeholder="e.g. 4000" inputmode="numeric">
              <span class="hint">Optional. Used only for simple payback. Leave blank to skip.</span>
            </div>
          </div>
        </details>

        <div class="btn-row">
          <button type="button" class="btn" id="reset-btn">Reset to state averages</button>
        </div>
      </form>

      <div class="panel results" id="results" aria-live="polite">
        <h2>Estimated annual heating cost</h2>
        <p class="panel-sub">Fuel cost only, at the prices entered on the left.</p>

        <div class="verdict" id="verdict" role="status">
          <p class="v-title" id="verdict-title">—</p>
          <p class="v-sub" id="verdict-sub">—</p>
        </div>

        <div class="stat-grid">
          <div class="stat hp">
            <div class="s-label"><span class="dot" aria-hidden="true"></span>Heat pump</div>
            <div class="s-value" id="res-hp-annual">—</div>
            <div class="s-unit">per year</div>
            <div class="s-meta" id="res-hp-meta">—</div>
          </div>
          <div class="stat gas">
            <div class="s-label"><span class="dot" aria-hidden="true"></span>Gas furnace</div>
            <div class="s-value" id="res-gas-annual">—</div>
            <div class="s-unit">per year</div>
            <div class="s-meta" id="res-gas-meta">—</div>
          </div>
        </div>

        <div class="chart-card">
          <h3>Annual heating cost</h3>
          <div class="bar-row">
            <div class="bar-label">Heat pump</div>
            <div class="bar-track"><div class="bar-fill hp" id="bar-hp"></div></div>
            <div class="bar-value" id="bar-hp-val">—</div>
          </div>
          <div class="bar-row">
            <div class="bar-label">Gas furnace</div>
            <div class="bar-track"><div class="bar-fill gas" id="bar-gas"></div></div>
            <div class="bar-value" id="bar-gas-val">—</div>
          </div>
          <p class="chart-note">Bars are scaled to the larger of the two annual costs.</p>
        </div>

        <div class="chart-card">
          <h3>10-year heating cost</h3>
          <div class="bar-row">
            <div class="bar-label">Heat pump</div>
            <div class="bar-track"><div class="bar-fill hp" id="bar-hp-10"></div></div>
            <div class="bar-value" id="bar-hp-10-val">—</div>
          </div>
          <div class="bar-row">
            <div class="bar-label">Gas furnace</div>
            <div class="bar-track"><div class="bar-fill gas" id="bar-gas-10"></div></div>
            <div class="bar-value" id="bar-gas-10-val">—</div>
          </div>
          <p class="chart-note">Simple sum at constant prices; no inflation, discounting or maintenance.</p>
        </div>

        <div class="kv-card">
          <h3>Summary</h3>
          <dl class="kv">
            <dt>Annual difference</dt><dd id="res-diff-annual">—</dd>
            <dt>10-year difference</dt><dd id="res-diff-10">—</dd>
            <dt>Cost per delivered MMBtu — heat pump</dt><dd id="res-hp-mmbtu">—</dd>
            <dt>Cost per delivered MMBtu — gas furnace</dt><dd id="res-gas-mmbtu">—</dd>
            <dt>Annual heating load used</dt><dd id="load-display">—</dd>
          </dl>
        </div>

        <div class="kv-card">
          <h3>Break-even electricity vs. gas price</h3>
          <dl class="kv">
            <dt>Break-even price ratio ($/kWh ÷ $/therm)</dt><dd id="be-ratio">—</dd>
            <dt>Your price ratio</dt><dd id="be-current">—</dd>
            <dt>Status</dt><dd><span class="badge" id="be-status">—</span></dd>
            <dt>Break-even electricity price at your gas rate</dt><dd id="be-elec">—</dd>
            <dt>Break-even gas price at your electric rate</dt><dd id="be-gas">—</dd>
          </dl>
          <p class="chart-note">Below the break-even ratio, the heat pump costs less per unit of heat delivered. With no backup heat, the ratio equals HSPF2 ÷ AFUE.</p>
        </div>

        <div class="kv-card">
          <h3>CO₂ emissions (fuel combustion only)</h3>
          <dl class="kv">
            <dt>Heat pump (electricity)</dt><dd id="co2-hp">—</dd>
            <dt>Gas furnace (natural gas)</dt><dd id="co2-gas">—</dd>
            <dt>Comparison</dt><dd id="co2-diff">—</dd>
          </dl>
          <p class="chart-note">U.S. average grid factor (EIA 2024: 785 lb CO₂/MWh = 0.356 kg/kWh) and EPA natural gas factor (53.06 kg CO₂/MMBtu = 5.306 kg/therm). Your local grid can be cleaner or dirtier.</p>
        </div>

        <div class="kv-card hidden" id="payback-card">
          <h3>Installed cost &amp; payback</h3>
          <dl class="kv">
            <dt>Installed cost difference (heat pump premium)</dt><dd id="payback-cost">—</dd>
            <dt>Simple payback</dt><dd id="payback-years">—</dd>
            <dt>10-year net after installed cost</dt><dd id="payback-net">—</dd>
          </dl>
          <p class="chart-note">Simple payback = installed cost premium ÷ annual fuel savings. Excludes financing, maintenance and any incentives or tax credits.</p>
        </div>

        <div class="kv-card">
          <h3>Assumptions used right now</h3>
          <ul class="assumptions" id="assumptions-list"></ul>
        </div>

        <p class="results-foot">Educational estimate only — not a quote. Actual costs depend on your home, climate, equipment, ductwork, fuel prices, maintenance and installer.</p>
      </div>
    </div>
  </div>
  <script id="uec-state-data" type="application/json">{data_json}</script>
</section>
"""


# --------------------------------------------------------------------------------------
# CTA placeholder + disclaimer
# --------------------------------------------------------------------------------------
def cta_placeholder() -> str:
    return """<aside class="cta-placeholder" aria-label="Affiliate placeholder">
    <span class="tag">Placeholder · not active</span>
    <h3>Partner slot: local heat pump and furnace install quotes</h3>
    <p>This box is reserved for an affiliate or lead-referral partner (for example an installer quote marketplace).
    No partner is connected yet, so nothing here is tracked, sponsored or endorsed. When a partner is added, this
    label will be replaced with a clear disclosure.</p>
  </aside>"""


def disclaimer() -> str:
    return """<p class="disclaimer">This calculator gives educational estimates from state-average prices and simplified
    engineering assumptions. It is not a quote, an energy audit, or professional advice, and it does not account for
    your specific equipment, ductwork, thermostat schedule, utility tariffs, taxes or incentives.</p>"""


def data_note(dates: dict) -> str:
    return (
        f"Prices: EIA residential average <strong>{esc(dates['elec_period_label'])}</strong> electricity and "
        f"<strong>{esc(str(dates['gas_period']))} annual</strong> natural gas. Climate: NOAA NCEI "
        f"<strong>{esc(str(dates['hdd_period']))}</strong> heating degree days. "
        f"Last checked <strong>{esc(dates['fetched_date'])}</strong>."
    )


# --------------------------------------------------------------------------------------
# Home page
# --------------------------------------------------------------------------------------
def home_faq(ds: dict, dates: dict) -> list[tuple[str, str]]:
    us = ds["us_summary"]
    us_ratio = (us["elec_cents_kwh"] / 100.0) / us["gas_usd_therm"]
    be_85_80 = 8.5 / 80.0
    be_95_95 = 9.5 / 95.0
    faq = [
        ("Is a heat pump cheaper than a gas furnace?",
         "It depends on the price of electricity relative to natural gas, the efficiency of both units and your climate. "
         "With no backup heat, the break-even electricity-to-gas price ratio is HSPF2 ÷ AFUE. For a standard heat pump "
         "(HSPF2 8.5) against an 80% AFUE furnace the break-even ratio is about " + f"{be_85_80:.3f}" + " ($/kWh ÷ $/therm); "
         "for a cold-climate heat pump (HSPF2 9.5) against a 95% AFUE furnace it is about " + f"{be_95_95:.3f}" + ". "
         "At the U.S. average residential prices in this dataset (" + f"{us['elec_cents_kwh']:.2f}" + "¢/kWh and "
         + money(us["gas_usd_therm"], 2) + "/therm, ratio " + f"{us_ratio:.3f}" + "), a standard heat pump costs more to run "
         "than an 80% AFUE furnace, while heat pumps usually beat propane, fuel oil and electric resistance heat. "
         "Enter your own state and rates in the calculator to see the answer for your home."),
        ("How many heating degree days (HDD) does my state have?",
         "Heating degree days measure how cold a climate is: each day's average temperature below 65 °F counts as that many "
         "degree days. The calculator uses NOAA NCEI 1991–2020 normals for each state (range: "
         + num(min(s["hdd"] for s in ds["states"])) + " HDD in Hawaii to " + num(max(s["hdd"] for s in ds["states"]))
         + " HDD in Alaska; the 51-area mean is " + num(ds["us_summary"]["hdd_mean"]) + "). Each state page shows its own value."),
        ("How is the annual heating load estimated?",
         "Annual heating load (MMBtu) = heated floor area (sq ft) × heat-loss coefficient (0.20, 0.28 or 0.40 Btu per hour "
         "per °F per sq ft for well-insulated, average or poorly insulated homes) × HDD × 24 hours ÷ 1,000,000. "
         "This is a degree-day planning estimate. If you know your actual annual heating load from fuel bills or an audit, "
         "switch the calculator to “Enter load (MMBtu)” for a more accurate comparison."),
        ("Where do the electricity and gas prices come from?",
         "Electricity: U.S. EIA Electric Power Monthly, Table 5.6.A — average residential price by state for "
         + dates["elec_period_label"] + " (released " + str(dates["elec_release"] or "monthly") + "). Natural gas: EIA "
         "Natural Gas Prices, average residential price by state, " + str(dates["gas_period"]) + " annual average, converted "
         "from $/Mcf to $/therm using EIA's 1,037 Btu/cf heat content (1 Mcf = 10.37 therms). Both are state averages and "
         "include fixed and volumetric charges; your own bill can differ substantially."),
        ("Does the calculator include air conditioning or installation costs?",
         "No. It compares heating fuel cost only. A heat pump also provides air conditioning, which is a real advantage in "
         "hot states but is not credited here. Installation cost, any ductwork changes, maintenance, incentives and tax "
         "credits are not included — you can enter an installed cost difference under Advanced options to see a simple payback."),
        ("How are CO₂ emissions compared?",
         "Heat pump emissions = heat-pump electricity (kWh) × 0.356 kg CO₂/kWh (EIA U.S. electricity profile 2024: 785 lb/MWh). "
         "Gas furnace emissions = natural gas input (therms) × 5.306 kg CO₂/therm (EPA GHG Emission Factors Hub 2025: 53.06 kg/MMBtu). "
         "These are combustion emissions using national average factors; state grids vary widely."),
    ]
    return faq


def render_home(ds: dict, dates: dict, compact: dict) -> str:
    faq = home_faq(ds, dates)
    faq_html = "\n".join(
        f'<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>' for q, a in faq
    )
    ld_faq = {
        "@context": "https://schema.org", "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq
        ],
    }
    ld_app = {
        "@context": "https://schema.org", "@type": "WebApplication",
        "name": "Heat Pump vs Gas Furnace Cost Calculator",
        "url": SITE_URL + "/",
        "applicationCategory": "UtilitiesApplication",
        "operatingSystem": "Any (web browser)",
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "description": "Compare annual heating costs of a heat pump and a gas furnace using state-average residential "
                       "electricity and natural gas prices from the U.S. EIA and NOAA heating degree days.",
        "featureList": ["State electricity and gas prices", "Heating degree day climate data",
                        "HSPF2 and AFUE efficiency inputs", "10-year cost comparison", "Break-even price ratio",
                        "CO2 emissions comparison"],
    }
    ld_site = {
        "@context": "https://schema.org", "@type": "WebSite",
        "name": SITE_NAME, "url": SITE_URL + "/",
    }

    state_items = "\n".join(
        f'<li><a href="states/{esc(s["slug"])}.html">{esc(s["name"])}'
        f'<span>{s["elec_cents_kwh"]:.1f}¢ · {num(s["hdd"])} HDD</span></a></li>'
        for s in ds["states"]
    )

    title = "Heat Pump vs. Gas Furnace Calculator — Heating Cost by State"
    desc = ("Compare heat pump vs. gas furnace annual heating costs with your state's EIA electricity and gas prices, "
            "NOAA heating degree days, HSPF2 and AFUE inputs, 10-year totals and CO2 emissions.")
    head = page_head(title, desc, "/", "", [ld_app, ld_faq, ld_site])

    return head + site_header("", "home") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <p class="eyebrow">Independent calculator · U.S. EIA &amp; NOAA data</p>
      <h1>Heat Pump vs. Gas Furnace: What Will It Cost to Heat Your Home?</h1>
      <p class="lede">Pick your state, adjust the efficiency of the equipment you are considering, and see the annual
      and 10-year heating cost of a heat pump compared with a gas furnace — plus the electricity-to-gas price ratio at
      which the two break even.</p>
      <ul class="source-strip" id="source-strip">
        <li><strong>Electricity</strong> EIA {esc(dates["elec_period_label"])}</li>
        <li><strong>Gas</strong> EIA {esc(str(dates["gas_period"]))} annual</li>
        <li><strong>Climate</strong> NOAA HDD {esc(str(dates["hdd_period"]))}</li>
        <li><strong>Last checked</strong> {esc(dates["fetched_date"])}</li>
      </ul>
    </div>
  </section>

  {calculator_section("", "", compact)}

  <section class="section">
    <div class="wrap two-col">
      <div class="card">
        <h3>How the comparison is calculated</h3>
        <p class="small">All inputs are visible and every number can be traced to the formulas on the
        <a href="methodology.html">methodology page</a>.</p>
        <div class="formula">Annual heating load (MMBtu)
  = floor area × UA factor × HDD × 24 ÷ 1,000,000

Heat pump electricity (kWh)
  = load ÷ (HSPF2 × 1,000)  [+ backup heat share ÷ 3,412]

Gas furnace fuel (therms)
  = load ÷ (AFUE ÷ 100) ÷ 100,000

Break-even price ratio ($/kWh ÷ $/therm)
  = HSPF2 ÷ AFUE   (no backup heat)</div>
        <p class="small">HSPF2 is the seasonally averaged heat output per unit of electricity (Btu per Wh); dividing by
        3.412 gives the seasonal COP (HSPF2 8.5 ≈ COP 2.49). AFUE is the fraction of gas energy delivered as heat.</p>
      </div>
      <div class="card">
        <h3>What the numbers are based on</h3>
        <ul class="assumptions">
          <li><strong>Electricity:</strong> EIA Electric Power Monthly, Table 5.6.A, residential average price by state,
          {esc(dates["elec_period_label"])}.</li>
          <li><strong>Natural gas:</strong> EIA average residential price by state, {esc(str(dates["gas_period"]))} annual,
          converted at 1,037 Btu/cf (1 Mcf = 10.37 therms).</li>
          <li><strong>Climate:</strong> NOAA NCEI 1991–2020 heating degree days (base 65 °F) by state.</li>
          <li><strong>CO₂ factors:</strong> EIA 2024 U.S. grid average (785 lb/MWh) and EPA 2025 natural gas factor
          (53.06 kg/MMBtu).</li>
          <li><strong>Emission &amp; cost scope:</strong> heating fuel only — cooling, ducts, maintenance and installation
          are not included unless you enter a cost difference.</li>
        </ul>
        <p class="small">{data_note(dates)} <a href="methodology.html">Full sources and equations →</a></p>
      </div>
    </div>
  </section>

  <section class="section" id="states">
    <div class="wrap">
      <h2>Browse state-by-state results</h2>
      <p class="lede" style="font-size:0.98rem">Each state page uses that state's own electricity price, natural gas price and
      heating degree days, with a calculator preset to local averages.</p>
      <ul class="state-grid">
{state_items}
      </ul>
      <p class="small" style="margin-top:12px"><a href="states/index.html">Open the full state table with prices and HDD →</a></p>
    </div>
  </section>

  <section class="section">
    <div class="wrap prose">
      <h2>Frequently asked questions</h2>
      <div class="faq">
{faq_html}
      </div>
      {cta_placeholder()}
      {disclaimer()}
    </div>
  </section>
</main>
""" + site_footer("", dates)


# --------------------------------------------------------------------------------------
# State pages
# --------------------------------------------------------------------------------------
def state_faq(st: dict, r: dict, dates: dict) -> list[tuple[str, str]]:
    name = st["name"]
    cheaper = r["cheaper"]
    hp_win = cheaper == "heat_pump"
    ratio = r["current_ratio"]
    be = r["breakeven_ratio"]
    hspf_needed = ratio * st.get("_afue", 80.0)
    afue_needed = st.get("_hspf2", 8.5) / ratio if ratio > 0 else float("nan")
    q1 = f"Is a heat pump cheaper than a gas furnace in {name}?"
    if st["postal"] == "HI":
        a1 = ("Heating demand is negligible in Hawaii's tropical climate (the 1991–2020 normal at Lihue, Kauai is "
              "1 heating degree day), so at average prices both a heat pump and a gas furnace would cost about a dollar "
              "a year for the default home. In Hawaii a heat pump is mainly an air-conditioning decision, which this "
              "heating-only calculator does not model.")
    elif hp_win:
        a1 = (f"At {name}'s average residential prices — {st['elec_cents_kwh']:.2f}¢/kWh for electricity and "
              f"${st['gas_usd_therm']:.3f}/therm for natural gas — a standard heat pump (HSPF2 8.5) costs about "
              f"{money(r['hp_annual'])} a year to heat an average 2,000 sq ft home, compared with {money(r['gas_annual'])} "
              f"for an 80% AFUE gas furnace. That is about {money(abs(r['annual_diff']))} less per year for the heat pump "
              f"at the default settings. Use the calculator above with your own rates and equipment.")
    elif cheaper == "gas":
        a1 = (f"At {name}'s average residential prices — {st['elec_cents_kwh']:.2f}¢/kWh for electricity and "
              f"${st['gas_usd_therm']:.3f}/therm for natural gas — an 80% AFUE gas furnace costs about "
              f"{money(r['gas_annual'])} a year to heat an average 2,000 sq ft home, compared with {money(r['hp_annual'])} "
              f"for a standard heat pump (HSPF2 8.5). Gas comes out about {money(abs(r['annual_diff']))} cheaper per year at "
              f"the default settings; a heat pump wins here only with cheaper electricity, a colder-climate unit or a "
              f"high-efficiency comparison — adjust the inputs above.")
    else:
        a1 = (f"At {name}'s average residential prices — {st['elec_cents_kwh']:.2f}¢/kWh and ${st['gas_usd_therm']:.3f}/therm — "
              f"a standard heat pump (HSPF2 8.5) and an 80% AFUE gas furnace cost about the same to run: "
              f"{money(r['hp_annual'])} versus {money(r['gas_annual'])} a year for an average 2,000 sq ft home.")

    q2 = f"What are {name}'s average electricity and natural gas prices?"
    a2 = (f"EIA reports an average residential electricity price of {st['elec_cents_kwh']:.2f} cents/kWh in {name} for "
          f"{dates['elec_period_label']} (U.S. average {ds_us_elec:.2f}¢). EIA's {dates['gas_period']} annual average "
          f"residential natural gas price was ${st['gas_usd_mcf']:.2f} per thousand cubic feet, equal to "
          f"${st['gas_usd_therm']:.3f} per therm at 1,037 Btu/cf. Both are state averages — local utility rates vary.")

    q3 = f"What efficiency does a heat pump need to beat a gas furnace in {name}?"
    a3 = (f"With an 80% AFUE gas furnace, the break-even electricity-to-gas price ratio is HSPF2 ÷ AFUE. {name}'s price ratio "
          f"is {ratio:.3f} ($/kWh ÷ $/therm), so a heat pump would need a seasonal HSPF2 of about {hspf_needed:.1f} to break even — "
          + ("within reach of cold-climate heat pumps." if hspf_needed <= 10.5 else "above what standard residential heat pumps deliver, "
             "which is why a gas furnace stays cheaper at these rates unless electricity gets cheaper or the furnace is less efficient.")
          + f" Against a 95% AFUE furnace the required HSPF2 would be about {ratio * 95:.1f}.")
    if st["postal"] == "HI":
        a3 = ("Heating is negligible in Hawaii, so the break-even ratio has little practical meaning there. For reference, at "
              f"Hawaii's average prices the ratio is {ratio:.3f}, which an 80% AFUE furnace would match with a heat pump of "
              f"about HSPF2 {hspf_needed:.1f}.")
    q4 = f"How many heating degree days does {name} have?"
    if st["postal"] == "HI":
        a4 = ("NOAA does not publish statewide heating degree days for Hawaii because its climate is tropical: "
              "heating demand is negligible. The calculator uses the 1991–2020 climate normal at Lihue, Kauai "
              f"({num(st['hdd'])} HDD). In Hawaii a heat pump is mainly an air-conditioning decision, which this "
              "heating calculator does not model.")
    elif st.get("hdd_station"):
        a4 = (f"{name} has {num(st['hdd'])} heating degree days (base 65 °F) in NOAA's 1991–2020 climate normals, taken at "
              f"{st['hdd_source'].split(' - ')[-1]}. The 51-area mean is {num(US_HDD_MEAN)} HDD.")
    else:
        a4 = (f"{name} averages {num(st['hdd'])} heating degree days per year (base 65 °F) in NOAA's 1991–2020 statewide "
              f"normals — {'above' if st['hdd'] > US_HDD_MEAN else 'below'} the 51-area mean of {num(US_HDD_MEAN)} HDD.")
    return [(q1, a1), (q2, a2), (q3, a3), (q4, a4)]


US_HDD_MEAN = 5190
ds_us_elec = 18.64


def render_state(ds: dict, st: dict, dates: dict, compact: dict, by_postal: dict) -> str:
    sc = dict(calc.DEFAULT_SCENARIO)
    sc["afue"] = 80.0
    sc["hspf2"] = 8.5
    r = calc.compute_for_state(st, sc)
    st2 = dict(st); st2["_afue"] = 80.0; st2["_hspf2"] = 8.5
    faq = state_faq(st2, r, dates)
    faq_html = "\n".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in faq)

    hp_win = r["cheaper"] == "heat_pump"
    winner = "heat pump" if hp_win else ("gas furnace" if r["cheaper"] == "gas" else "a near tie")
    diff_abs = abs(r["annual_diff"])
    yoy = ""
    if st.get("elec_prev_cents_kwh"):
        yoy_pct = (st["elec_cents_kwh"] / st["elec_prev_cents_kwh"] - 1) * 100
        yoy = f" ({yoy_pct:+.1f}% vs {dates['elec_prev_label']})"

    # Climate sentence
    ratio_hdd = st["hdd"] / US_HDD_MEAN if US_HDD_MEAN else 0
    if st["postal"] == "HI":
        climate_note = ("Hawaii's climate is tropical, so heating demand is negligible (the calculator uses the 1991–2020 "
                        "normal of 1 HDD at Lihue, Kauai) and the heating cost difference above is only a few dollars a year. "
                        "In Hawaii a heat pump is mainly an air-conditioning decision, which this heating-only estimate does not model.")
    elif ratio_hdd >= 1.3:
        climate_note = (f"{st['name']} is a cold climate: {num(st['hdd'])} HDD is {pct((ratio_hdd - 1) * 100)} above the "
                        f"51-area mean of {num(US_HDD_MEAN)}. In cold climates standard heat pumps rely more on backup heat, "
                        "so check the “cold-climate heat pump” preset and the resistance backup heat share under Advanced options.")
    elif ratio_hdd <= 0.6:
        climate_note = (f"{st['name']} has a mild heating season: {num(st['hdd'])} HDD is {pct((1 - ratio_hdd) * 100)} below "
                        f"the 51-area mean of {num(US_HDD_MEAN)}. Heating loads are small, and a heat pump's cooling benefit "
                        "(not included in this heating-only estimate) matters more here.")
    else:
        climate_note = (f"{st['name']}'s {num(st['hdd'])} HDD is close to the 51-area mean of {num(US_HDD_MEAN)}, a mixed "
                        "heating climate typical of much of the United States.")

    hdd_src_short = "NOAA NCEI Climate at a Glance (1991–2020)" if not st.get("hdd_station") else \
        ("NOAA NCEI 1991–2020 Climate Normals, " + st["hdd_source"].split(" - ")[-1])

    # Required HSPF2 to break even against an 80% furnace
    hspf_needed = r["current_ratio"] * 80.0
    if st["postal"] == "HI":
        beat_text = ("Hawaii is tropical: with 1 heating degree day (Lihue normal) the estimated annual heating cost is "
                     f"about {money_smart(r['hp_annual'])} for a heat pump and {money_smart(r['gas_annual'])} for a gas furnace "
                     "for the default 2,000 sq ft home. Natural gas is rarely available to Hawaii homes and the real decision "
                     "is about cooling, which this heating-only estimate does not cover.")
    elif hp_win:
        beat_text = (f"At {st['name']}'s average prices the default comparison already favors the heat pump: "
                     f"{money(r['hp_annual'])} a year versus {money(r['gas_annual'])} for an 80% AFUE gas furnace, "
                     f"a difference of {money(diff_abs)} a year ({money(abs(r['savings_total']))} over 10 years). "
                     f"A standard heat pump only needs HSPF2 above {min(hspf_needed, 99):.1f} to stay ahead of an 80% furnace at these rates.")
    elif r["cheaper"] == "gas":
        if hspf_needed <= 12.5:
            tail = (f"Only a heat pump with a seasonal HSPF2 above about {hspf_needed:.1f} would break even against an 80% "
                    "AFUE furnace at these prices — cold-climate models reach roughly 9–10, so gas stays cheaper at average rates.")
        else:
            tail = (f"That would require a seasonal HSPF2 of about {hspf_needed:.1f}, far above residential heat pumps "
                    "(cold-climate models are roughly HSPF2 9–10). Gas is the cheaper operating choice at average rates here.")
        beat_text = (f"At {st['name']}'s average prices ({st['elec_cents_kwh']:.2f}¢/kWh and ${st['gas_usd_therm']:.3f}/therm) "
                     f"the electricity-to-gas ratio is {r['current_ratio']:.3f}, above the break-even ratio of "
                     f"{r['breakeven_ratio']:.3f} for a standard heat pump (HSPF2 8.5) and an 80% AFUE furnace. " + tail +
                     f" A high-efficiency 95% AFUE furnace lowers the break-even ratio further.")
    else:
        beat_text = ("At these average prices the standard heat pump and an 80% AFUE gas furnace cost nearly the same "
                     "to run; small changes in rates or equipment efficiency decide the winner.")

    breadcrumbs = [
        ("Home", SITE_URL + "/"),
        ("By state", SITE_URL + "/states/"),
        (st["name"], SITE_URL + f"/states/{st['slug']}.html"),
    ]
    ld_faq = {
        "@context": "https://schema.org", "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq],
    }
    ld_crumb = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": nm,
             "item": SITE_URL + path} for i, (nm, path) in enumerate(breadcrumbs)
        ],
    }
    ld_app = {
        "@context": "https://schema.org", "@type": "WebApplication",
        "name": f"Heat Pump vs Gas Furnace Cost Calculator — {st['name']}",
        "url": SITE_URL + f"/states/{st['slug']}.html",
        "applicationCategory": "UtilitiesApplication", "operatingSystem": "Any (web browser)",
        "isAccessibleForFree": True, "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }

    title = f"Heat Pump vs. Gas Furnace Cost in {st['name']} ({dates['gas_period']} Rates)"
    desc = (f"{st['name']} residential electricity averages {st['elec_cents_kwh']:.2f}¢/kWh ({dates['elec_period_label']}) "
            f"and natural gas ${st['gas_usd_therm']:.2f}/therm ({dates['gas_period']}). Estimate annual and 10-year heating "
            f"costs for a heat pump vs. a gas furnace.")
    head = page_head(title, desc, f"/states/{st['slug']}.html", "../", [ld_faq, ld_crumb, ld_app])

    facts = f"""<ul class="state-facts">
        <li><span class="f-label">Electricity (residential)</span><span class="f-value">{st['elec_cents_kwh']:.2f}¢ / kWh</span>
            <span class="f-meta">EIA, {esc(dates['elec_period_label'])}{esc(yoy)}</span></li>
        <li><span class="f-label">Natural gas (residential)</span><span class="f-value">${st['gas_usd_therm']:.3f} / therm</span>
            <span class="f-meta">EIA, {esc(str(dates['gas_period']))} annual (${st['gas_usd_mcf']:.2f}/Mcf)</span></li>
        <li><span class="f-label">Heating degree days</span><span class="f-value">{num(st['hdd'])} HDD</span>
            <span class="f-meta">{esc(hdd_src_short)}</span></li>
      </ul>"""

    glance = f"""<div class="table-scroll">
        <table class="data">
          <caption class="small" style="text-align:left;padding:10px 12px 0">Default comparison for {esc(st['name'])}: 2,000 sq ft home, average insulation, standard heat pump (HSPF2 8.5) vs. gas furnace (80% AFUE), no backup heat. Fuel cost only.</caption>
          <thead><tr><th>Metric</th><th class="num">Heat pump</th><th class="num">Gas furnace</th></tr></thead>
          <tbody>
            <tr><td>Estimated annual heating cost</td><td class="num">{money_smart(r['hp_annual'])}</td><td class="num">{money_smart(r['gas_annual'])}</td></tr>
            <tr><td>10-year heating cost (constant prices)</td><td class="num">{money_smart(r['hp_total'])}</td><td class="num">{money_smart(r['gas_total'])}</td></tr>
            <tr><td>Annual energy use</td><td class="num">{num(r['hp_kwh'])} kWh</td><td class="num">{num(r['gas_therms'])} therms</td></tr>
            <tr><td>Cost per delivered MMBtu</td><td class="num">{money(r['hp_cost_per_mmbtu'], 2)}</td><td class="num">{money(r['gas_cost_per_mmbtu'], 2)}</td></tr>
            <tr><td>CO₂ emissions (national average grid)</td><td class="num">{num(r['co2_hp_kg'])} kg</td><td class="num">{num(r['co2_gas_kg'])} kg</td></tr>
          </tbody>
        </table>
      </div>
      <p class="small" style="margin-top:8px">Estimated annual heating load: {num(r['load_mmbtu'], 1)} MMBtu ({num(st['hdd'])} HDD × 2,000 sq ft × 0.28 Btu/h·°F·sq ft × 24 h). Cheaper option at these defaults: <strong>{esc(winner)}</strong>.</p>"""

    neighbors = st.get("neighbors") or []
    if neighbors:
        nb = "".join(
            f'<li><a href="{esc(by_postal[p]["slug"])}.html">{esc(by_postal[p]["name"])}</a></li>' for p in neighbors
        )
        nb_html = f'<h3>Compare nearby states</h3>\n<ul class="neighbor-links">{nb}</ul>'
    else:
        nb_html = ('<h3>Compare other states</h3>\n<ul class="neighbor-links">'
                   '<li><a href="index.html">All states</a></li>'
                   '<li><a href="../index.html">U.S. average calculator</a></li></ul>')

    hdd_note_html = ""
    if st.get("hdd_note"):
        hdd_note_html = f'<p class="small"><strong>Note on HDD:</strong> {esc(st["hdd_note"])}</p>'

    if st["postal"] == "HI":
        lede_inner = (f"Hawaii's climate is tropical, so heating demand is negligible: the 1991–2020 NOAA normal at Lihue, "
                      f"Kauai is <strong>{num(st['hdd'])} heating degree day</strong>, and at Hawaii's average prices "
                      f"({st['elec_cents_kwh']:.2f}¢/kWh electricity in {esc(dates['elec_period_label'])} and "
                      f"${st['gas_usd_therm']:.3f}/therm natural gas in {esc(str(dates['gas_period']))}) the default 2,000 sq ft "
                      f"home is estimated to cost about <strong>{money_smart(r['hp_annual'])}/yr</strong> to heat with a standard "
                      f"heat pump and <strong>{money_smart(r['gas_annual'])}/yr</strong> with an 80% AFUE gas furnace. "
                      "In Hawaii a heat pump is mainly an air-conditioning decision, which this heating-only calculator does not model.")
    else:
        lede_inner = (f"Using {esc(st['name'])}'s average residential prices — <strong>{st['elec_cents_kwh']:.2f}¢/kWh</strong> "
                      f"electricity ({esc(dates['elec_period_label'])}, EIA) and <strong>${st['gas_usd_therm']:.3f}/therm</strong> natural gas "
                      f"({esc(str(dates['gas_period']))} annual, EIA) — a typical 2,000 sq ft home with average insulation is estimated to spend "
                      f"<strong>{money(r['hp_annual'])}/yr</strong> to heat with a standard heat pump (HSPF2 8.5) versus "
                      f"<strong>{money(r['gas_annual'])}/yr</strong> with an 80% AFUE gas furnace: <strong>{esc(winner)}</strong> is cheaper by "
                      f"about {money(diff_abs)} a year at these defaults.")

    return head + site_header("../", "states") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="../index.html">Home</a><span>›</span><a href="index.html">By state</a><span>›</span>{esc(st['name'])}</nav>
      <p class="eyebrow">State result · EIA &amp; NOAA data</p>
      <h1>Heat Pump vs. Gas Furnace Cost in {esc(st['name'])}</h1>
      <p class="lede">{lede_inner}</p>
      {facts}
    </div>
  </section>

  {calculator_section("../", st["postal"], compact)}

  <section class="section">
    <div class="wrap">
      <h2>{esc(st['name'])} at a glance</h2>
      {glance}
      <div class="two-col" style="margin-top:20px">
        <div class="card">
          <h3>What would it take for a heat pump to win in {esc(st['name'])}?</h3>
          <p style="margin-top:0">{esc(beat_text)}</p>
          <p class="small">Break-even price ratio: <strong>{r['breakeven_ratio']:.3f}</strong> ($/kWh ÷ $/therm).
          {esc(st['name'])} ratio: <strong>{r['current_ratio']:.3f}</strong>. Break-even electricity price at the state's gas
          price: <strong>{money(r['breakeven_elec_at_gas'], 3)}/kWh</strong>; break-even gas price at the state's electric
          price: <strong>{money(r['breakeven_gas_at_elec'], 2)}/therm</strong>.</p>
        </div>
        <div class="card">
          <h3>Climate and heating load</h3>
          <p style="margin-top:0">{esc(climate_note)}</p>
          <p class="small">HDD source: {esc(st['hdd_source'])}. See <a href="../methodology.html">methodology</a> for the load formula.</p>
          {hdd_note_html}
        </div>
      </div>
      <div style="margin-top:22px">
        {nb_html}
      </div>
    </div>
  </section>

  <section class="section">
    <div class="wrap prose">
      <h2>{esc(st['name'])} FAQ</h2>
      <div class="faq">
{faq_html}
      </div>
      {cta_placeholder()}
      {disclaimer()}
      <p class="small">{data_note(dates)}</p>
    </div>
  </section>
</main>
""" + site_footer("../", dates)


# --------------------------------------------------------------------------------------
# States index
# --------------------------------------------------------------------------------------
def render_states_index(ds: dict, dates: dict, compact: dict) -> str:
    rows = []
    for s in sorted(ds["states"], key=lambda x: x["name"]):
        r = calc.compute_for_state(s)
        cheap = "Heat pump" if r["cheaper"] == "heat_pump" else ("Gas furnace" if r["cheaper"] == "gas" else "Tie")
        rows.append(
            f'<tr><td><a href="{esc(s["slug"])}.html">{esc(s["name"])}</a></td>'
            f'<td class="num">{s["elec_cents_kwh"]:.2f}¢</td>'
            f'<td class="num">${s["gas_usd_therm"]:.3f}</td>'
            f'<td class="num">{num(s["hdd"])}</td>'
            f'<td class="num">{money(r["hp_annual"])}</td>'
            f'<td class="num">{money(r["gas_annual"])}</td>'
            f'<td>{cheap}</td></tr>'
        )
    us = ds["us_summary"]
    title = "Heat Pump vs. Gas Furnace Cost by State — Full Table"
    desc = ("Electricity price, natural gas price, heating degree days and estimated annual heating cost for a heat pump "
            "vs. an 80% AFUE gas furnace in all 50 states and Washington, DC (2,000 sq ft home, average insulation).")
    head = page_head(title, desc, "/states/", "../")
    return head + site_header("../", "states") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="../index.html">Home</a><span>›</span>By state</nav>
      <p class="eyebrow">State table</p>
      <h1>Heat Pump vs. Gas Furnace Cost by State</h1>
      <p class="lede">State-average residential electricity ({esc(dates['elec_period_label'])}, EIA) and natural gas
      ({esc(str(dates['gas_period']))} annual, EIA) prices, NOAA heating degree days, and the default annual heating cost
      for a 2,000 sq ft home with average insulation (HSPF2 8.5 vs. 80% AFUE). U.S. average: {us['elec_cents_kwh']:.2f}¢/kWh,
      ${us['gas_usd_therm']:.3f}/therm, mean {num(us['hdd_mean'])} HDD. Last checked {esc(dates['fetched_date'])}.</p>
    </div>
  </section>
  <section class="section">
    <div class="wrap">
      <div class="table-scroll">
        <table class="data">
          <thead><tr><th>State</th><th class="num">Electricity (¢/kWh)</th><th class="num">Gas ($/therm)</th>
          <th class="num">HDD</th><th class="num">Heat pump ($/yr)</th><th class="num">Gas furnace ($/yr)</th>
          <th>Cheaper (defaults)</th></tr></thead>
          <tbody>
{''.join(rows)}
          </tbody>
        </table>
      </div>
      <p class="small" style="margin-top:10px">Open any state for its full calculator, assumptions and FAQ.
      The default comparison is an estimate, not a recommendation for your specific home.</p>
    </div>
  </section>
</main>
""" + site_footer("../", dates)


# --------------------------------------------------------------------------------------
# Methodology page
# --------------------------------------------------------------------------------------
def render_methodology(ds: dict, dates: dict) -> str:
    src = ds["meta"]["sources"]
    c = ds["meta"]["constants"]
    rows = [
        ("Residential electricity price by state", "EIA Electric Power Monthly, Table 5.6.A "
         "(Residential column, cents/kWh)", esc(dates["elec_period_label"]),
         esc(str(src["electricity"].get("release_date") or "monthly release")), src["electricity"]["url"]),
        ("Residential natural gas price by state", "EIA Natural Gas Prices — Average Residential Price by State, "
         "annual ($/Mcf). Converted to $/therm: ÷ 10.37", f"{esc(str(dates['gas_period']))} annual",
         esc(str(src["natural_gas"].get("release_date") or "")), src["natural_gas"]["url"]),
        ("Heating degree days (base 65 °F)", "NOAA NCEI Climate at a Glance — statewide annual HDD, 1991–2020 base "
         "period average; 1991–2020 U.S. Climate Normals at representative stations for DC and AK", "1991–2020",
         "static normals", "https://www.ncei.noaa.gov/access/monitoring/climate-at-a-glance/"),
        ("Electricity CO₂ factor", "EIA U.S. Electricity Profile 2024: 785 lb CO₂/MWh (0.785 lb/kWh = 0.356 kg/kWh)",
         "2024", "Nov 2025", "https://www.eia.gov/electricity/state/"),
        ("Natural gas CO₂ factor", "U.S. EPA GHG Emission Factors Hub (2025), Table 1: 53.06 kg CO₂/MMBtu "
         "(5.306 kg/therm)", "2025", "Jan 2025", "https://www.epa.gov/climateleadership/ghg-emission-factors-hub"),
        ("Natural gas heat content", "EIA FAQ: U.S. average delivered natural gas 1,037 Btu/cf (1 Mcf = 10.37 therms)",
         "2025", "—", "https://www.eia.gov/tools/faqs/faq.php?id=45"),
    ]
    src_rows = "".join(
        f'<tr><td><strong>{esc(a)}</strong></td><td>{esc(b)}</td><td>{esc(p)}</td><td>{esc(rel)}</td>'
        f'<td><a href="{esc(u)}" rel="nofollow noopener" target="_blank">{esc(short_url(u))}</a></td></tr>'
        for a, b, p, rel, u in rows
    )

    log_entries = []
    if UPDATE_LOG.exists():
        for ln in UPDATE_LOG.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    log_entries.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
    log_rows = "".join(
        f'<tr><td class="nowrap">{esc(e.get("fetched_at", ""))}</td><td>{esc(e.get("fetch_method", ""))}</td>'
        f'<td>{esc(str(e.get("electricity_period", "")))}</td><td>{esc(str(e.get("gas_period", "")))}</td>'
        f'<td class="num">{e.get("states", "")}</td><td><code>{esc(e.get("sha256_16", ""))}</code></td></tr>'
        for e in log_entries[-24:]
    ) or '<tr><td colspan="6">No update log entries yet.</td></tr>'

    hdd_notes = []
    for s in ds["states"]:
        if s.get("hdd_station") or s.get("hdd_note"):
            note = s.get("hdd_note") or ("1991–2020 Climate Normals at " + s["hdd_source"].split(" - ")[-1] +
                                          f" (station {s['hdd_station']})")
            hdd_notes.append(f'<li><strong>{esc(s["name"])}:</strong> {num(s["hdd"])} HDD — {esc(note)}</li>')
    hdd_notes_html = "".join(hdd_notes)

    title = "Methodology, Formulas and Data Sources"
    desc = ("How the heat pump vs. gas furnace calculator works: formulas, unit conversions, EIA and NOAA data sources, "
            "emission factors, assumptions, limitations and the automatic update log.")
    head = page_head(title, desc, "/methodology.html", "")
    return head + site_header("", "methodology") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="index.html">Home</a><span>›</span>Methodology</nav>
      <p class="eyebrow">Transparency</p>
      <h1>Methodology, formulas and data sources</h1>
      <p class="lede">Every number this site shows comes from a public U.S. government dataset or from a formula listed
      below. Data was last checked on <strong>{esc(dates['fetched_date'])}</strong>; the automatic update log is at the bottom of this page.</p>
    </div>
  </section>

  <section class="section">
    <div class="wrap prose prose-wide">
      <h2>1. Data sources</h2>
      <div class="table-scroll">
        <table class="data fixed">
          <colgroup><col style="width:17%"><col style="width:35%"><col style="width:10%"><col style="width:12%"><col style="width:26%"></colgroup>
          <thead><tr><th>Dataset</th><th>Source and table</th><th>Period</th><th>Release</th><th>Link</th></tr></thead>
          <tbody>{src_rows}</tbody>
        </table>
      </div>
      <p class="small">State prices are averages across all residential customers in each state. They include
      commodity and delivery charges as reported to EIA, but not every fixed monthly charge, tax or rider on your bill.
      EIA monthly figures are preliminary and may be revised.</p>

      <h3>Heating degree days for DC, Alaska and Hawaii</h3>
      <p>NOAA's Climate at a Glance statewide HDD series covers the 48 contiguous states. For the remaining jurisdictions
      the calculator uses the 1991–2020 U.S. Climate Normals annual HDD at a representative station:</p>
      <ul>{hdd_notes_html}</ul>

      <h2>2. Units and conversions</h2>
      <ul>
        <li>1 kWh = 3,412 Btu</li>
        <li>1 therm = 100,000 Btu; 1 MMBtu = 1,000,000 Btu = 10 therms</li>
        <li>Natural gas: 1 Mcf (1,000 ft³) = 1.037 MMBtu = 10.37 therms at EIA's 2025 U.S. average heat content of 1,037 Btu/cf,
          so <code>$/therm = $/Mcf ÷ 10.37</code></li>
        <li>HSPF2 (Btu of heat per Wh of electricity) → seasonal COP = HSPF2 ÷ 3.412</li>
        <li>Emission factors used: electricity {c['elec_co2_lb_per_kwh']} lb CO₂/kWh ({c['elec_co2_kg_per_kwh']} kg/kWh);
          natural gas {c['gas_co2_kg_per_mmbtu']} kg CO₂/MMBtu ({c['gas_co2_kg_per_therm']} kg/therm)</li>
      </ul>

      <h2>3. Formulas</h2>
      <h3>Annual heating load (when estimated from home size)</h3>
      <div class="formula">Load (MMBtu/yr) = floor area (sq ft) × UA factor (Btu per h·°F·sq ft) × HDD (°F·day) × 24 h/day ÷ 1,000,000</div>
      <p>UA factors: <strong>0.20</strong> well insulated / newer tight home; <strong>0.28</strong> average existing home;
      <strong>0.40</strong> poorly insulated / older leaky home. These are whole-house heat-loss coefficients used for
      planning comparisons; a real house also depends on shape, windows, foundation, duct location and internal gains.
      Users can instead enter an annual load in MMBtu directly.</p>

      <h3>Heat pump electricity</h3>
      <div class="formula">kWh = (1 − backup share) × Load_Btu ÷ (HSPF2 × 1,000) + backup share × Load_Btu ÷ 3,412</div>
      <p>HSPF2 is the DOE seasonal heating efficiency rating (Btu of heat per Wh). Because its test conditions represent a
      mixed climate, a single HSPF2 value over- or under-states a specific home; the optional “resistance backup heat share”
      models the extra electricity used by backup strips in colder weather (COP 1 for that share).</p>

      <h3>Gas furnace fuel</h3>
      <div class="formula">Therms = Load_Btu ÷ (AFUE ÷ 100) ÷ 100,000</div>
      <p>AFUE is the annual fuel utilization efficiency: 80% for a standard furnace, 95% for a condensing furnace (typical presets).</p>

      <h3>Annual and 10-year cost</h3>
      <div class="formula">Heat pump cost  = kWh × electricity price ($/kWh)
Gas furnace cost = therms × gas price ($/therm)
Difference       = gas furnace cost − heat pump cost   (positive = heat pump cheaper)
10-year total    = annual cost × 10   (constant prices, no discounting)</div>

      <h3>Break-even electricity-to-gas price ratio</h3>
      <div class="formula">Cost per Btu equal when:  P_elec ÷ (HSPF2 × 1,000) = P_gas ÷ (AFUE/100 × 100,000)
  ⇒ P_elec ÷ P_gas = HSPF2 ÷ AFUE        (with no backup heat)

  With backup heat:  P_elec ÷ P_gas = [ (1−s)/(HSPF2×1,000) + s/3,412 ] × (AFUE/100 × 100,000)</div>
      <p>Example: HSPF2 8.5 and AFUE 80% give a break-even ratio of 0.106. If electricity is $0.15/kWh and gas is
      $1.50/therm, the actual ratio is 0.100 — slightly below break-even, so the heat pump costs a little less to run.</p>

      <h3>CO₂ emissions</h3>
      <div class="formula">Heat pump  CO₂ (kg) = kWh × 0.3561
Gas furnace CO₂ (kg) = therms × 5.306</div>
      <p>Combustion emissions only, using national average factors; upstream methane leakage, fuel production and
      transmission losses are not included. State electricity factors range from roughly 0.03 to 0.9 kg CO₂/kWh, so a
      clean or coal-heavy local grid changes the CO₂ comparison substantially.</p>

      <h2>4. Defaults and assumptions</h2>
      <ul>
        <li>Default home: 2,000 sq ft, average insulation (UA 0.28), state HDD from NOAA 1991–2020 normals.</li>
        <li>Default equipment: standard heat pump HSPF2 8.5; gas furnace 80% AFUE; no backup heat.</li>
        <li>10-year comparison: simple sum at today's prices — no price escalation, inflation, discounting, maintenance
          or equipment lifetime adjustment.</li>
        <li>Simple payback (optional): installed cost premium ÷ annual fuel savings; incentives and tax credits excluded.</li>
      </ul>

      <h2>5. Limitations</h2>
      <ul>
        <li>Heating only. A heat pump's air-conditioning value is not credited; in mild or hot states that omission can make
          the heat pump look worse relative to a gas furnace plus a separate air conditioner.</li>
        <li>No comparison with propane, fuel oil, electric resistance or geothermal systems in this version.</li>
        <li>State-average prices are not your utility's tariff. Time-of-use rates, delivery charges, minimum bills and seasonal
          tiers are not modeled.</li>
        <li>The HSPF2/AFUE ratings are standardized test values; real performance varies with sizing, ducts, thermostat
          settings, house airtightness and climate severity.</li>
        <li>Installed costs, permitting, electrical panel upgrades, ductwork and rebates vary by location and are not estimated
          here.</li>
      </ul>

      <h2>6. Update log</h2>
      <p>The site is regenerated by a scheduled GitHub Actions workflow that fetches the latest EIA and NOAA data, runs the
      unit tests and rebuilds the static pages. Each fetch that changes the data adds an entry here.</p>
      <div class="table-scroll">
        <table class="data update-log">
          <thead><tr><th>Fetched (UTC)</th><th>Method</th><th>Electricity period</th><th>Gas period</th><th class="num">States</th><th>Data hash</th></tr></thead>
          <tbody>{log_rows}</tbody>
        </table>
      </div>
      <p class="small">Current build: {esc(dates['fetched_iso'])} · data/state_rates.json ·
      <a href="index.html">Back to the calculator</a></p>

      {disclaimer()}
    </div>
  </section>
</main>
""" + site_footer("", dates)


def short_url(u: str) -> str:
    return u.replace("https://", "").replace("http://", "")[:70]


# --------------------------------------------------------------------------------------
# sitemap / robots / assets
# --------------------------------------------------------------------------------------
def render_sitemap(ds: dict, dates: dict) -> str:
    lastmod = dates["fetched_iso"][:10]
    urls = [
        ("/", "1.0"),
        ("/states/", "0.9"),
    ]
    for s in ds["states"]:
        urls.append((f"/states/{s['slug']}.html", "0.8"))
    urls.append(("/methodology.html", "0.5"))
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, prio in urls:
        out.append(f"  <url><loc>{esc(SITE_URL + path)}</loc><lastmod>{lastmod}</lastmod>"
                   f"<changefreq>monthly</changefreq><priority>{prio}</priority></url>")
    out.append("</urlset>")
    return "\n".join(out) + "\n"


def render_robots() -> str:
    return f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n"


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="12" fill="#12253a"/>
<rect x="12" y="14" width="30" height="10" rx="2" fill="#5b9bd5"/>
<rect x="12" y="30" width="40" height="10" rx="2" fill="#d08a2c"/>
<text x="12" y="57" font-family="Arial, Helvetica, sans-serif" font-size="11" font-weight="700" fill="#ffffff">HP vs GAS</text>
</svg>
"""


# --------------------------------------------------------------------------------------
# Main build
# --------------------------------------------------------------------------------------
def build() -> dict:
    ds = calc.load_dataset(DATA_FILE)
    dates = meta_dates(ds)
    compact = compact_states(ds)
    by_postal = {s["postal"]: s for s in ds["states"]}

    global US_HDD_MEAN, ds_us_elec
    US_HDD_MEAN = ds["us_summary"]["hdd_mean"]
    ds_us_elec = ds["us_summary"]["elec_cents_kwh"]

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    (DIST_DIR / "states").mkdir(parents=True)
    (DIST_DIR / "assets").mkdir(parents=True)

    # assets
    for name in ("style.css", "calc-core.js", "app.js"):
        shutil.copyfile(ASSETS_DIR / name, DIST_DIR / "assets" / name)
    (DIST_DIR / "assets" / "favicon.svg").write_text(FAVICON, encoding="utf-8")

    # site-root files from site_assets/verification/ (e.g. Google Search Console
    # google<token>.html) — copied verbatim to the site root so they survive every rebuild.
    verification_files = []
    verification_dir = ASSETS_DIR / "verification"
    if verification_dir.is_dir():
        for vf in sorted(verification_dir.iterdir()):
            if vf.is_file():
                shutil.copyfile(vf, DIST_DIR / vf.name)
                verification_files.append(vf.name)

    # pages
    (DIST_DIR / "index.html").write_text(render_home(ds, dates, compact), encoding="utf-8")
    (DIST_DIR / "states" / "index.html").write_text(render_states_index(ds, dates, compact), encoding="utf-8")
    for st in ds["states"]:
        (DIST_DIR / "states" / f"{st['slug']}.html").write_text(
            render_state(ds, st, dates, compact, by_postal), encoding="utf-8")
    (DIST_DIR / "methodology.html").write_text(render_methodology(ds, dates), encoding="utf-8")

    # crawler files
    (DIST_DIR / "sitemap.xml").write_text(render_sitemap(ds, dates), encoding="utf-8")
    (DIST_DIR / "robots.txt").write_text(render_robots(), encoding="utf-8")
    # Cloudflare Pages / GitHub Pages 404
    (DIST_DIR / "404.html").write_text(
        page_head("Page not found", "The page you requested does not exist.", "/404.html", BASE_PATH, noindex=True)
        + site_header(BASE_PATH, "") + f"""<main id="main"><section class="hero"><div class="wrap">
        <p class="eyebrow">404</p><h1>Page not found</h1>
        <p class="lede">That page does not exist. Try the <a href="{BASE_PATH}index.html">calculator</a> or
        <a href="{BASE_PATH}states/index.html">browse results by state</a>.</p></div></section></main>"""
        + site_footer(BASE_PATH, dates), encoding="utf-8")

    html_files = sorted(p.relative_to(DIST_DIR).as_posix() for p in DIST_DIR.rglob("*.html"))
    summary = {
        "dist": str(DIST_DIR),
        "pages_html": len(html_files),
        "state_pages": len(ds["states"]),
        "sitemap_urls": len(ds["states"]) + 3,
        "verification_files": verification_files,
        "site_url": SITE_URL,
        "fetched_at": ds["meta"]["fetched_at"],
    }
    return summary


if __name__ == "__main__":
    s = build()
    print(json.dumps(s, indent=2, ensure_ascii=False))
    print("Build OK:", s["pages_html"], "HTML pages (", s["state_pages"], "state pages )")
