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
from datetime import datetime, timedelta, timezone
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
        "period": str(ds["meta"]["sources"]["natural_gas"]["period"]),
        "elec_period": str(ds["meta"]["sources"]["electricity"]["period"]),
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
    built = datetime.now(timezone.utc)
    next_first = (dt.replace(day=28) + timedelta(days=4)).replace(day=1)
    elec_period = str(m["electricity"]["period"])
    gas_period = str(m["natural_gas"]["period"])
    elec_label = period_label(elec_period)
    gas_label = period_label(gas_period)
    same_period = elec_period == gas_period
    return {
        "fetched_iso": fetched,
        "fetched_date": dt.strftime("%B %-d, %Y") if os.name != "nt" else dt.strftime("%B %d, %Y"),
        "built_iso": built.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "built_date": built.strftime("%B %-d, %Y") if os.name != "nt" else built.strftime("%B %d, %Y"),
        "next_update_label": next_first.strftime("%B %-d, %Y") if os.name != "nt" else next_first.strftime("%B %d, %Y"),
        "next_update_iso": next_first.strftime("%Y-%m-%d"),
        "elec_period": elec_period,
        "elec_period_label": elec_label,
        "elec_year": elec_period[:4] if len(elec_period) >= 4 else elec_period,
        "elec_prev_label": period_label(m["electricity"].get("prev_period") or ""),
        "elec_release": pretty_date(m["electricity"].get("release_date")),
        "gas_period": gas_period,
        "gas_period_label": gas_label,
        "gas_year": gas_period[:4] if len(gas_period) >= 4 else gas_period,
        "gas_prev_label": period_label(m["natural_gas"].get("prev_period") or ""),
        "gas_release": pretty_date(m["natural_gas"].get("release_date")),
        "hdd_period": m["hdd"]["period"],
        "same_period": same_period,
        "price_basis_label": (f"{elec_period} annual state averages for both electricity and natural gas"
                               if same_period and elec_label.endswith("annual")
                               else f"{elec_label} electricity and {gas_label} natural gas"),
    }


def period_label(period: str) -> str:
    """'2025' -> '2025 annual'; '2026-10' -> 'October 2026'."""
    p = str(period or "").strip()
    if len(p) == 4 and p.isdigit():
        return f"{p} annual"
    return month_label(p)


def pretty_date(raw) -> str:
    """Normalize '11/30/2026' or 'October 21, 2026' to 'November 30, 2026'."""
    if not raw:
        return ""
    s = str(raw).strip()
    for fmt in ("%m/%d/%Y", "%B %d, %Y", "%B %-d, %Y", "%b %d, %Y"):
        try:
            d = datetime.strptime(s, fmt)
            return f"{d.strftime('%B')} {d.day}, {d.year}"
        except ValueError:
            continue
    return s


def month_label(period: str) -> str:
    names = ["January", "February", "March", "April", "May", "June", "July", "August",
             "September", "October", "November", "December"]
    try:
        y, m = period.split("-")
        return f"{names[int(m) - 1]} {y}"
    except Exception:
        return str(period)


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
    <p>{esc(SITE_NAME)} — independent calculator. Prices: U.S. EIA {esc(dates["price_basis_label"])}. Climate: NOAA NCEI
    heating degree days ({esc(str(dates["hdd_period"]))}). Data last checked {esc(dates["fetched_date"])}; next automatic
    update {esc(dates["next_update_label"])} (monthly on the 1st). Educational estimates only, not a quote or professional advice.</p>
    <nav aria-label="Footer">
      <a href="{root}index.html">Calculator</a>
      <a href="{root}states/index.html">By state</a>
      <a href="{root}methodology.html">Methodology &amp; sources</a>
      <a href="{root}about.html">About</a>
      <a href="{root}privacy.html">Privacy</a>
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
def calculator_section(root: str, preset_postal: str, compact: dict, dates: dict) -> str:
    data_json = json.dumps(compact, ensure_ascii=False).replace("</", "<\\/")
    preset_attr = preset_postal or ""
    us_elec = compact["us"]["elec_cents_kwh"] / 100.0
    us_gas = compact["us"]["gas_usd_therm"]
    us_hdd = compact["us"]["hdd"]
    if dates["same_period"]:
        price_line = (f"EIA {esc(dates['price_basis_label'])} "
                      f"(electricity released {esc(dates['elec_release'] or 'annually')}; natural gas released "
                      f"{esc(dates['gas_release'] or 'annually')})")
    else:
        price_line = f"EIA {esc(dates['price_basis_label'])}"
    return f"""<section class="calc-section" id="calculator-section" aria-label="Calculator">
  <div class="wrap">
    <ul class="data-status" id="data-status" aria-label="Data status">
      <li><strong>Price data:</strong> {price_line}</li>
      <li><strong>Climate:</strong> NOAA NCEI {esc(str(dates['hdd_period']))} heating degree days</li>
      <li><strong>Last checked:</strong> {esc(dates['fetched_date'])}</li>
      <li><strong>Next automatic update:</strong> {esc(dates['next_update_label'])} (monthly on the 1st)</li>
    </ul>
    <div class="calc-grid" id="calculator" data-root="{root}" data-preset-state="{esc(preset_attr)}">
      <form class="panel" id="calc-form" novalidate aria-label="Heating cost inputs" onsubmit="return false">
        <h2>Your inputs</h2>
        <p class="panel-sub">Defaults use EIA state-average annual prices. Change any value to match your home.</p>

        <fieldset>
          <div class="field">
            <label for="state">State</label>
            <select id="state" name="state"></select>
            <span class="hint" id="rate-hint">State-average residential electricity and natural gas prices.</span>
          </div>
          <div class="field-row">
            <div class="field">
              <label for="elec-price">Electricity <span class="req">($/kWh)</span></label>
              <input type="number" id="elec-price" name="elec-price" min="0.01" max="2" step="0.0001" value="{us_elec:.4f}" inputmode="decimal">
            </div>
            <div class="field">
              <label for="gas-price">Natural gas <span class="req">($/therm)</span></label>
              <input type="number" id="gas-price" name="gas-price" min="0.1" max="20" step="0.0001" value="{us_gas:.4f}" inputmode="decimal">
            </div>
          </div>
        </fieldset>

        <fieldset>
          <div class="fieldset-title">Annual heating load</div>
          <div class="field">
            <div class="segmented segmented-3" role="radiogroup" aria-label="How to specify the heating load">
              <label><input type="radio" name="loadmode" value="estimate" checked> Home size &amp; climate</label>
              <label><input type="radio" name="loadmode" value="bill"> Winter gas bill</label>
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
                <input type="number" id="hdd" name="hdd" min="0" max="15000" step="10" value="{round(us_hdd)}" inputmode="numeric">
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
          <div id="bill-fields" class="hidden">
            <div class="field-row">
              <div class="field">
                <label for="winter-bill">Average monthly winter gas bill <span class="req">($)</span></label>
                <input type="number" id="winter-bill" name="winter-bill" min="0" max="5000" step="5" value="" placeholder="e.g. 150" inputmode="decimal">
              </div>
              <div class="field">
                <label for="bill-months">Heating months like this <span class="req">(per year)</span></label>
                <input type="number" id="bill-months" name="bill-months" min="1" max="12" step="1" value="6" inputmode="numeric">
              </div>
            </div>
            <span class="hint"><strong>How this is estimated:</strong> annual heating load (MMBtu) = monthly winter bill × heating months ÷ gas price ($/therm) × furnace efficiency (AFUE ÷ 100) × 0.1 MMBtu per therm. Example: $150 × 6 months ÷ $1.50/therm × 0.80 × 0.1 = 48.0 MMBtu. Use the part of the bill that pays for heating only — if you also use gas for hot water or cooking, subtract your typical summer gas bill first. See the <a href="{root}methodology.html#bill">formula</a>.</span>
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
                <option value="8.5" selected>Standard — most homes (HSPF2 8.5)</option>
                <option value="9.5">Cold-climate — colder regions (HSPF2 9.5)</option>
                <option value="7.5">Older or budget model (HSPF2 7.5)</option>
                <option value="custom">Custom rating</option>
              </select>
            </div>
            <div class="field">
              <label for="hspf2">HSPF2 rating <span class="req">(higher = better)</span></label>
              <input type="number" id="hspf2" name="hspf2" min="5" max="14" step="0.1" value="8.5" inputmode="decimal">
            </div>
          </div>
          <span class="hint" style="margin-top:-8px;margin-bottom:12px;display:block">HSPF2 is the U.S. DOE seasonal heating rating for heat pumps: about 8.5 for a standard unit, 9.5 for cold-climate models. Seasonal COP = HSPF2 ÷ 3.412 (8.5 ≈ COP 2.49).</span>
          <div class="field-row">
            <div class="field">
              <label for="afue-preset">Gas furnace type</label>
              <select id="afue-preset" name="afue-preset">
                <option value="80" selected>Standard — 80% AFUE</option>
                <option value="95">High-efficiency — 95% AFUE</option>
                <option value="custom">Custom rating</option>
              </select>
            </div>
            <div class="field">
              <label for="afue">AFUE <span class="req">(%)</span></label>
              <input type="number" id="afue" name="afue" min="50" max="100" step="1" value="80" inputmode="decimal">
            </div>
          </div>
          <span class="hint" style="margin-top:-8px;display:block">AFUE is the share of gas energy the furnace turns into heat (80% standard, 95% high-efficiency condensing).</span>
        </fieldset>

        <fieldset>
          <div class="fieldset-title">Installed cost &amp; incentives (optional)</div>
          <div class="field">
            <label for="install-diff">Extra upfront cost of a heat pump <span class="req">($)</span></label>
            <input type="number" id="install-diff" name="install-diff" min="0" step="100" value="" placeholder="e.g. 4000" inputmode="numeric">
            <span class="hint">Installed heat pump cost minus installed gas furnace cost. Leave blank to compare operating cost only.</span>
          </div>
          <div class="field">
            <label for="hp-incentive">Heat pump incentives / rebates <span class="req">($)</span></label>
            <input type="number" id="hp-incentive" name="hp-incentive" min="0" step="100" value="" placeholder="e.g. 2000" inputmode="numeric">
            <span class="hint">Tax credits and utility rebates you expect for the heat pump. Check DSIRE and ENERGY STAR (links in the results).</span>
          </div>
        </fieldset>

        <details class="advanced">
          <summary>Advanced: resistance backup heat</summary>
          <div class="adv-body">
            <div class="field">
              <label for="aux-share">Resistance backup heat share (%)</label>
              <input type="number" id="aux-share" name="aux-share" min="0" max="50" step="1" value="0" inputmode="decimal">
              <span class="hint">Share of the annual heating load met by electric resistance backup heat (COP 1). Standard units in cold climates often cover 5–15%; cold-climate units usually under 5%. Default 0%.</span>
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

        <div class="results-empty hidden" id="results-empty" hidden>
          <svg class="empty-icon" viewBox="0 0 48 48" width="44" height="44" aria-hidden="true" focusable="false">
            <rect x="9" y="6" width="30" height="36" rx="4" fill="none" stroke="currentColor" stroke-width="2.5"/>
            <path d="M16 17h16M16 24h16M16 31h10" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/>
          </svg>
          <p class="empty-title" id="results-empty-title">Enter your average monthly winter gas bill above to calculate your home's heating cost.</p>
          <p class="empty-sub" id="results-empty-sub">Results appear here as soon as a valid value is entered.</p>
        </div>

        <div id="results-body">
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

        <div class="note-card" id="cooling-note">
          <h3>Cooling value is not included</h3>
          <p>This calculator compares <strong>heating costs only</strong>. If you are also replacing an air conditioner — or you
          use central A/C — a heat pump provides cooling as well, often at higher efficiency than a separate air conditioner,
          so the real-world advantage can be larger than the heating numbers alone. The value depends on your cooling use,
          climate and equipment, so no dollar amount is assumed here.</p>
        </div>

        <div class="kv-card tco-card" id="tco-card">
          <h3>10-year total cost of ownership &amp; payback</h3>
          <dl class="kv">
            <dt>Extra upfront cost, heat pump vs. gas furnace</dt><dd id="tco-upfront">—</dd>
            <dt>Heat pump incentives / rebates</dt><dd id="tco-incentive">—</dd>
            <dt>Net upfront cost (heat pump)</dt><dd id="tco-net">—</dd>
            <dt>10-year cost — heat pump (net upfront + 10 yrs operating)</dt><dd id="tco-hp">—</dd>
            <dt>10-year cost — gas furnace (10 yrs operating)</dt><dd id="tco-gas">—</dd>
            <dt>10-year difference</dt><dd id="tco-diff">—</dd>
            <dt>Simple payback</dt><dd id="tco-payback">—</dd>
          </dl>
          <p class="chart-note" id="tco-note">10-year TCO = (installed cost premium − heat pump incentives) + 10 years of operating cost at
          constant prices. Simple payback = net upfront cost ÷ annual fuel savings. Excludes maintenance, financing, price
          escalation and cooling value. Enter an upfront cost above to include installation cost.</p>
        </div>

        <div class="kv-card">
          <h3>Assumptions used right now</h3>
          <ul class="assumptions" id="assumptions-list"></ul>
        </div>

        <section class="next-steps" id="next-steps" aria-label="Next steps">
          <h3>Next steps</h3>
          <div class="step-buttons">
            <button type="button" class="btn btn-primary" id="copy-summary-btn">Copy summary &amp; share link</button>
            <span class="copy-status" id="copy-status" role="status" aria-live="polite"></span>
          </div>
          <p class="small">Copies a plain-text summary of these results plus a link that reopens the calculator with your inputs.</p>
          <ul class="next-list">
            <li><strong>Check incentives and tax credits (official sources):</strong>
              <a href="https://www.dsireusa.org/" target="_blank" rel="noopener noreferrer">DSIRE — state, local and utility incentives</a> ·
              <a href="https://www.energystar.gov/about/federal_tax_credits" target="_blank" rel="noopener noreferrer">ENERGY STAR — federal tax credits</a> ·
              <a href="https://www.energystar.gov/" target="_blank" rel="noopener noreferrer">ENERGY STAR</a></li>
            <li><strong>Compare local installation quotes:</strong> ask licensed local HVAC contractors for written quotes for both a
              heat pump and a gas furnace, including any electrical panel, ductwork or thermostat changes. No quote partner is
              connected to this site yet.</li>
            <li><strong>Check your utility's rate plan:</strong> ask about time-of-use, heat-pump or off-peak rates and efficiency
              rebates — state averages do not reflect your utility's tariff.</li>
          </ul>
          <p class="transparency-note">Transparency: this calculator has no ads and no affiliate or lead-referral links. If partner
          links are added later, they will be clearly labeled and will never change the calculated results or rankings.</p>
        </section>

        <p class="results-foot">Educational estimate only — not a quote. Actual costs depend on your home, climate, equipment, ductwork, fuel prices, maintenance and installer.</p>
        </div>
      </div>
    </div>
  </div>
  <script id="uec-state-data" type="application/json">{data_json}</script>
</section>
"""


# --------------------------------------------------------------------------------------
# Disclaimer + data note
# --------------------------------------------------------------------------------------
def disclaimer() -> str:
    return """<p class="disclaimer">This calculator gives educational estimates from state-average annual prices and simplified
    engineering assumptions. It is not a quote, an energy audit, or professional advice, and it does not account for
    your specific equipment, ductwork, thermostat schedule, utility tariffs, taxes or all incentives. Check current
    incentives with the official sources linked in the results and confirm costs with licensed local contractors.</p>"""


def data_note(dates: dict) -> str:
    return (
        f"Prices: U.S. EIA <strong>{esc(dates['price_basis_label'])}</strong> "
        f"(electricity: Electric Power Annual, Table 2.10, released {esc(dates['elec_release'] or 'annually')}; "
        f"natural gas: EIA annual residential price, released {esc(dates['gas_release'] or 'annually')}). "
        f"Climate: NOAA NCEI <strong>{esc(str(dates['hdd_period']))}</strong> heating degree days. "
        f"Data last checked <strong>{esc(dates['fetched_date'])}</strong> · next automatic update "
        f"<strong>{esc(dates['next_update_label'])}</strong> (monthly on the 1st)."
    )


# --------------------------------------------------------------------------------------
# Home page
# --------------------------------------------------------------------------------------
def home_faq(ds: dict, dates: dict) -> list[tuple[str, str]]:
    us = ds["us_summary"]
    us_ratio = (us["elec_cents_kwh"] / 100.0) / us["gas_usd_therm"]
    be_85_80 = 8.5 / 80.0
    be_95_95 = 9.5 / 95.0
    year = dates["gas_year"]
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
         "Three ways. (1) Home size and climate: annual heating load (MMBtu) = heated floor area (sq ft) × heat-loss coefficient "
         "(0.20, 0.28 or 0.40 Btu per hour per °F per sq ft for well-insulated, average or poorly insulated homes) × HDD × 24 hours "
         "÷ 1,000,000. (2) Winter gas bill: annual heating load (MMBtu) = average monthly winter gas bill ($) × heating months ÷ "
         "gas price ($/therm) × furnace efficiency (AFUE ÷ 100) × 0.1 MMBtu per therm. This assumes the bill is for heating only; "
         "subtract your typical summer gas bill first if you also use gas for hot water or cooking. (3) Enter load (MMBtu) directly "
         "from fuel bills or an energy audit."),
        ("Where do the electricity and gas prices come from?",
         "Both prices are calendar-year " + year + " annual state residential averages from the U.S. Energy Information "
         "Administration, so electricity and gas are compared on exactly the same period. Electricity: EIA Electric Power Annual, "
         "Table 2.10 — average residential price by state, " + str(year) + " (final annual data, released "
         + str(dates["elec_release"] or "annually") + "). Natural gas: EIA Natural Gas Prices, average residential price by state, "
         + str(year) + " annual average (released " + str(dates["gas_release"] or "annually") + "), converted from $/Mcf to "
         "$/therm using EIA's 1,037 Btu/cf heat content (1 Mcf = 10.37 therms). Both are state averages and include fixed and "
         "volumetric charges; your own bill can differ substantially."),
        ("Does the calculator include air conditioning or installation costs?",
         "Air conditioning: no — this is a heating-only comparison. A heat pump also provides cooling, which can be a real "
         "advantage if you are replacing an air conditioner too, but it depends on your cooling use and equipment, so no dollar "
         "value is assumed. Installation: enter the extra upfront cost of a heat pump over a gas furnace and any heat pump "
         "incentives or rebates in the main form. The calculator then shows simple payback and 10-year total cost of ownership "
         "(TCO) = (installed cost premium − incentives) + 10 years of operating cost. Maintenance, financing and price "
         "escalation are not included."),
        ("What is included in the 10-year total cost of ownership and payback?",
         "Heat pump 10-year TCO = net upfront cost (installed heat pump cost minus installed gas furnace cost, minus heat pump "
         "incentives/rebates) + 10 years of heat pump operating cost. Gas furnace 10-year TCO = 10 years of gas furnace operating "
         "cost, since the gas furnace is the baseline. Simple payback = net upfront cost premium ÷ annual fuel savings (only when "
         "the heat pump costs less to run). The calculation uses today's prices with no inflation, discounting, maintenance or "
         "financing. Incentive rules vary by location and income — confirm them with DSIRE and ENERGY STAR."),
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
        "featureList": ["State electricity and gas prices (EIA annual averages, matched period)",
                        "Heating degree day climate data", "HSPF2 and AFUE efficiency inputs",
                        "Winter gas bill load estimator", "10-year cost comparison", "Break-even price ratio",
                        "10-year total cost of ownership and simple payback", "CO2 emissions comparison"],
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

    title = f"Heat Pump vs. Gas Furnace Calculator — Heating Cost by State ({dates['gas_year']} Data)"
    desc = ("Compare heat pump vs. gas furnace annual heating costs with EIA " + dates["elec_year"] +
            " annual state electricity and gas prices, NOAA heating degree days, HSPF2 and AFUE inputs, "
            "10-year total cost of ownership, simple payback and CO2 emissions.")
    head = page_head(title, desc, "/", "", [ld_app, ld_faq, ld_site])

    return head + site_header("", "home") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <p class="eyebrow">Independent calculator · U.S. EIA &amp; NOAA data</p>
      <h1>Heat Pump vs. Gas Furnace: What Will It Cost to Heat Your Home?</h1>
      <p class="lede">Pick your state, adjust the efficiency of the equipment you are considering, and see the annual
      and 10-year heating cost of a heat pump compared with a gas furnace — plus the electricity-to-gas price ratio at
      which the two break even, and the 10-year cost of ownership and payback once you add installation costs and incentives.</p>
      <ul class="source-strip" id="source-strip">
        <li><strong>Electricity</strong> EIA {esc(dates["elec_period_label"])}</li>
        <li><strong>Gas</strong> EIA {esc(dates["gas_period_label"])}</li>
        <li><strong>Climate</strong> NOAA HDD {esc(str(dates["hdd_period"]))}</li>
        <li><strong>Last checked</strong> {esc(dates["fetched_date"])}</li>
        <li><strong>Next update</strong> {esc(dates["next_update_label"])}</li>
      </ul>
    </div>
  </section>

  {calculator_section("", "", compact, dates)}

  <section class="section">
    <div class="wrap two-col">
      <div class="card">
        <h3>How the comparison is calculated</h3>
        <p class="small">All inputs are visible and every number can be traced to the formulas on the
        <a href="methodology.html">methodology page</a>.</p>
        <div class="formula">Annual heating load (MMBtu)
  = floor area × UA factor × HDD × 24 ÷ 1,000,000
  or: winter gas bill × months ÷ gas $/therm × AFUE/100 × 0.1

Heat pump electricity (kWh)
  = load ÷ (HSPF2 × 1,000)  [+ backup heat share ÷ 3,412]

Gas furnace fuel (therms)
  = load ÷ (AFUE ÷ 100) ÷ 100,000

Break-even price ratio ($/kWh ÷ $/therm)
  = HSPF2 ÷ AFUE   (no backup heat)

10-year TCO = (installed cost premium − incentives) + 10 × annual cost
Simple payback = net upfront premium ÷ annual savings</div>
        <p class="small">HSPF2 is the seasonally averaged heat output per unit of electricity (Btu per Wh); dividing by
        3.412 gives the seasonal COP (HSPF2 8.5 ≈ COP 2.49). AFUE is the fraction of gas energy delivered as heat.</p>
      </div>
      <div class="card">
        <h3>What the numbers are based on</h3>
        <ul class="assumptions">
          <li><strong>Electricity:</strong> EIA Electric Power Annual, Table 2.10, residential average price by state,
          {esc(dates["elec_period_label"])} (final annual data, released {esc(dates["elec_release"] or "annually")}).</li>
          <li><strong>Natural gas:</strong> EIA average residential price by state, {esc(dates["gas_period_label"])}
          (released {esc(dates["gas_release"] or "annually")}), converted at 1,037 Btu/cf (1 Mcf = 10.37 therms).</li>
          <li><strong>Same period for both fuels:</strong> electricity and natural gas both use calendar-year
          {esc(dates["gas_year"])} annual state averages, so the comparison is not distorted by seasonal or single-month price swings.</li>
          <li><strong>Climate:</strong> NOAA NCEI 1991–2020 heating degree days (base 65 °F) by state.</li>
          <li><strong>CO₂ factors:</strong> EIA 2024 U.S. grid average (785 lb/MWh) and EPA 2025 natural gas factor
          (53.06 kg/MMBtu).</li>
          <li><strong>Scope:</strong> heating fuel and optional installed-cost items — cooling value, ducts, maintenance
          and financing are not included.</li>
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
      {disclaimer()}
      <p class="small">Learn more <a href="about.html">about this calculator</a> and how we handle <a href="privacy.html">privacy</a>.</p>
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
          f"{dates['elec_period_label']} (U.S. average {ds_us_elec:.2f}¢; Electric Power Annual, Table 2.10). EIA's "
          f"{dates['gas_period_label']} residential natural gas price for {name} was ${st['gas_usd_mcf']:.2f} per "
          f"thousand cubic feet, equal to ${st['gas_usd_therm']:.3f} per therm at 1,037 Btu/cf. Both are calendar-year "
          f"{dates['gas_year']} state averages, so the two fuels are compared on the same period — local utility rates vary.")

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
    gas_yoy = ""
    if st.get("gas_prev_usd_mcf"):
        gy_pct = (st["gas_usd_mcf"] / st["gas_prev_usd_mcf"] - 1) * 100
        gas_yoy = f" ({gy_pct:+.1f}% vs {dates['gas_prev_label']})"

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
        ("Home", "/"),
        ("By state", "/states/"),
        (st["name"], f"/states/{st['slug']}.html"),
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

    title = f"Heat Pump vs. Gas Furnace Cost in {st['name']} ({dates['gas_year']} Annual Rates)"
    desc = (f"{st['name']} residential electricity averages {st['elec_cents_kwh']:.2f}¢/kWh and natural gas "
            f"${st['gas_usd_therm']:.3f}/therm — EIA {dates['gas_year']} annual state averages. Estimate annual and "
            f"10-year heating costs, simple payback and total cost of ownership for a heat pump vs. a gas furnace.")
    head = page_head(title, desc, f"/states/{st['slug']}.html", "../", [ld_faq, ld_crumb, ld_app])

    facts = f"""<ul class="state-facts">
        <li><span class="f-label">Electricity (residential)</span><span class="f-value">{st['elec_cents_kwh']:.2f}¢ / kWh</span>
            <span class="f-meta">EIA, {esc(dates['elec_period_label'])} average{esc(yoy)}</span></li>
        <li><span class="f-label">Natural gas (residential)</span><span class="f-value">${st['gas_usd_therm']:.3f} / therm</span>
            <span class="f-meta">EIA, {esc(dates['gas_period_label'])} average{esc(gas_yoy)} (${st['gas_usd_mcf']:.2f}/Mcf)</span></li>
        <li><span class="f-label">Heating degree days</span><span class="f-value">{num(st['hdd'])} HDD</span>
            <span class="f-meta">{esc(hdd_src_short)}</span></li>
      </ul>"""

    glance = f"""<div class="table-scroll">
        <table class="data">
          <caption class="small" style="text-align:left;padding:10px 12px 0">Default comparison for {esc(st['name'])}: 2,000 sq ft home, average insulation, standard heat pump (HSPF2 8.5) vs. gas furnace (80% AFUE), no backup heat, EIA {esc(dates['gas_year'])} annual state-average prices. Fuel cost only.</caption>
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
                      f"({st['elec_cents_kwh']:.2f}¢/kWh electricity, {esc(dates['elec_period_label'])} EIA, and "
                      f"${st['gas_usd_therm']:.3f}/therm natural gas, {esc(dates['gas_period_label'])} EIA) the default 2,000 sq ft "
                      f"home is estimated to cost about <strong>{money_smart(r['hp_annual'])}/yr</strong> to heat with a standard "
                      f"heat pump and <strong>{money_smart(r['gas_annual'])}/yr</strong> with an 80% AFUE gas furnace. "
                      "In Hawaii a heat pump is mainly an air-conditioning decision, which this heating-only calculator does not model.")
    else:
        lede_inner = (f"Using {esc(st['name'])}'s average residential prices — <strong>{st['elec_cents_kwh']:.2f}¢/kWh</strong> "
                      f"electricity ({esc(dates['elec_period_label'])}, EIA) and <strong>${st['gas_usd_therm']:.3f}/therm</strong> natural gas "
                      f"({esc(dates['gas_period_label'])}, EIA) — both for the same calendar year, a typical 2,000 sq ft home with average insulation is estimated to spend "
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

  {calculator_section("../", st["postal"], compact, dates)}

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
      {disclaimer()}
      <p class="small">{data_note(dates)}</p>
      <p class="small">Learn more <a href="../about.html">about this calculator</a> and how we handle <a href="../privacy.html">privacy</a>.</p>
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
    desc = (f"Electricity price, natural gas price, heating degree days and estimated annual heating cost for a heat pump "
            f"vs. an 80% AFUE gas furnace in all 50 states and Washington, DC (EIA {dates['gas_year']} annual state averages; "
            "2,000 sq ft home, average insulation).")
    ld_crumb = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": "By state", "item": SITE_URL + "/states/"},
        ],
    }
    head = page_head(title, desc, "/states/", "../", [ld_crumb])
    return head + site_header("../", "states") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="../index.html">Home</a><span>›</span>By state</nav>
      <p class="eyebrow">State table</p>
      <h1>Heat Pump vs. Gas Furnace Cost by State</h1>
      <p class="lede">State-average residential electricity ({esc(dates['elec_period_label'])}, EIA) and natural gas
      ({esc(dates['gas_period_label'])}, EIA) prices — both calendar-year {esc(dates['gas_year'])}, same period — NOAA heating degree days, and the default annual heating cost
      for a 2,000 sq ft home with average insulation (HSPF2 8.5 vs. 80% AFUE). U.S. average: {us['elec_cents_kwh']:.2f}¢/kWh,
      ${us['gas_usd_therm']:.3f}/therm, mean {num(us['hdd_mean'])} HDD. Last checked {esc(dates['fetched_date'])}; next automatic update {esc(dates['next_update_label'])}.</p>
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
        ("Residential electricity price by state", "EIA Electric Power Annual, Table 2.10 — Average Price of Electricity "
         "to Ultimate Customers by State (Residential column, cents/kWh, calendar-year annual average, final data)",
         esc(dates["elec_period_label"]),
         esc(dates["elec_release"] or str(src["electricity"].get("release_date") or "")), src["electricity"]["url"]),
        ("Residential natural gas price by state", "EIA Natural Gas Prices — Average Residential Price by State, "
         "annual ($/Mcf). Converted to $/therm: ÷ 10.37", esc(dates["gas_period_label"]),
         esc(dates["gas_release"] or str(src["natural_gas"].get("release_date") or "")), src["natural_gas"]["url"]),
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
    desc = (f"How the heat pump vs. gas furnace calculator works: matched EIA {dates['gas_year']} annual electricity and gas "
            "prices, NOAA degree days, formulas for load, payback and 10-year TCO, emission factors, limitations and the update log.")
    ld_crumb = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": "Methodology", "item": SITE_URL + "/methodology.html"},
        ],
    }
    head = page_head(title, desc, "/methodology.html", "", [ld_crumb])
    return head + site_header("", "methodology") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="index.html">Home</a><span>›</span>Methodology</nav>
      <p class="eyebrow">Transparency</p>
      <h1>Methodology, formulas and data sources</h1>
      <p class="lede">Every number this site shows comes from a public U.S. government dataset or from a formula listed
      below. Data was last checked on <strong>{esc(dates['fetched_date'])}</strong>; the next automatic update is scheduled for
      <strong>{esc(dates['next_update_label'])}</strong> (monthly on the 1st, 06:00 UTC). The update log is at the bottom of this page.</p>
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
      commodity and delivery charges as reported to EIA, but not every fixed monthly charge, tax or rider on your bill.</p>

      <div class="callout" id="period-alignment">
        <h3>Same period for both fuels: calendar-year {esc(dates['gas_year'])} annual averages</h3>
        <p>Electricity (EIA Electric Power Annual, Table 2.10) and natural gas (EIA Natural Gas Prices, annual) are both
        <strong>calendar-year {esc(dates['gas_year'])} state residential averages</strong> from the U.S. Energy Information
        Administration. Using matched annual data avoids distorting the comparison — for example, comparing a single autumn
        month of electricity prices with a full-year gas average — and averages out seasonal price swings in both fuels.
        The monthly update script checks that the two sources report the same year and only saves a new dataset when they match;
        if the sources differ, it falls back to the public annual tables so the periods stay aligned.</p>
      </div>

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

      <h3 id="bill">Annual heating load from a winter gas bill</h3>
      <div class="formula">Annual heating gas spend ($) = average monthly winter gas bill ($) × heating months
Gas input (therms)           = spend ÷ gas price ($/therm)
Annual heating load (MMBtu)  = therms × (AFUE ÷ 100) × 0.1 MMBtu per therm</div>
      <p>This optional input mode converts a monthly winter gas bill into an annual heating load. It assumes the bill amount
      is for heating only and that the same monthly bill applies for the number of heating months you enter (default 6).
      If your gas bill also covers a water heater, stove or dryer, subtract your typical summer (non-heating) gas bill first.
      The resulting load is an estimate and depends on the furnace efficiency (AFUE) you enter above.</p>

      <h3>Installed cost, incentives, payback and 10-year TCO</h3>
      <div class="formula">Net upfront cost          = installed heat pump cost − installed gas furnace cost − heat pump incentives/rebates
Simple payback (years)    = net upfront cost ÷ annual fuel savings   (heat pump cheaper to run; 0 if net cost ≤ 0)
10-year TCO (heat pump)   = net upfront cost + 10 × heat pump annual cost
10-year TCO (gas furnace) = 10 × gas furnace annual cost   (the gas furnace is the baseline)
10-year difference        = gas furnace TCO − heat pump TCO</div>
      <p>The installed cost premium and incentives are optional user inputs; the site does not assume a default installation
      price or rebate because both vary widely by location, equipment and household income. Incentives and tax credits listed
      on DSIRE and ENERGY STAR should be confirmed for your address and tax situation.</p>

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
        <li>Prices: EIA {esc(dates['price_basis_label'])} (calendar-year {esc(dates['gas_year'])}) — the same period for both fuels.</li>
        <li>Winter gas bill mode: assumes the average monthly winter bill is for heating only and applies for the number of
          heating months entered (default 6). It uses the gas price and furnace AFUE entered above to convert the bill into
          delivered heat (MMBtu).</li>
        <li>10-year comparison: simple sum at today's prices — no price escalation, inflation, discounting, maintenance
          or equipment lifetime adjustment.</li>
        <li>Simple payback and 10-year TCO (optional): use the installed cost premium and heat pump incentives/rebates you
          enter. Payback = net upfront cost ÷ annual fuel savings; TCO = net upfront cost + 10 years of operating cost.
          Incentives are applied to the heat pump only; no default rebate or installation price is assumed.</li>
      </ul>

      <h2>5. Limitations</h2>
      <ul>
        <li>Heating only. A heat pump's air-conditioning value is not credited; in mild or hot states that omission can make
          the heat pump look worse relative to a gas furnace plus a separate air conditioner. If you are also replacing an
          air conditioner, the heat pump's cooling benefit can make it more attractive than the heating numbers alone, but
          its value depends on your cooling use, climate and equipment and is not estimated in dollars here.</li>
        <li>No comparison with propane, fuel oil, electric resistance or geothermal systems in this version.</li>
        <li>State-average prices are not your utility's tariff. Time-of-use rates, delivery charges, minimum bills and seasonal
          tiers are not modeled.</li>
        <li>The HSPF2/AFUE ratings are standardized test values; real performance varies with sizing, ducts, thermostat
          settings, house airtightness and climate severity.</li>
        <li>Installed costs, permitting, electrical panel upgrades, ductwork and rebates vary by location and are not estimated
          here — enter your own quotes and incentives to see payback and TCO.</li>
      </ul>

      <h2>6. Update log and schedule</h2>
      <p>The site is regenerated by a scheduled GitHub Actions workflow that runs on the 1st of every month at 06:00 UTC
      (15:00 Korea Standard Time). It fetches the latest EIA and NOAA data, checks that the electricity and natural gas
      periods match, runs the unit tests and rebuilds the static pages. Each fetch that changes the data adds an entry here.
      Last checked: <strong>{esc(dates['fetched_date'])}</strong> · Next automatic update: <strong>{esc(dates['next_update_label'])}</strong>.</p>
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
# About and Privacy pages
# --------------------------------------------------------------------------------------
REPO_URL = "https://github.com/eugeneytkim-web/us-energy-calc"
ISSUES_URL = REPO_URL + "/issues"
GITHUB_PRIVACY_URL = "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement"


def _page_crumb(name: str, path: str) -> dict:
    return {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": name, "item": SITE_URL + path},
        ],
    }


def render_about(ds: dict, dates: dict) -> str:
    title = "About — Independent Heat Pump vs. Gas Furnace Heating Cost Calculator"
    desc = ("About this independent heat pump vs. gas furnace heating cost calculator: who runs it, the EIA and NOAA "
            "data behind it, editorial independence, and how to report a correction or contact us.")
    head = page_head(title, desc, "/about.html", "", [_page_crumb("About", "/about.html")])
    return head + site_header("", "") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="index.html">Home</a><span>›</span>About</nav>
      <p class="eyebrow">About</p>
      <h1>About this calculator</h1>
      <p class="lede">A free, independent tool for comparing the heating cost of a heat pump and a gas furnace using
      public U.S. government data. No account, no ads, and no affiliate links are needed to use it.</p>
    </div>
  </section>

  <section class="section">
    <div class="wrap prose">
      <h2>What this site does</h2>
      <p>Heat Pump vs. Gas Furnace Calculator compares the estimated annual and 10-year cost of heating a home with an
      air-source heat pump versus a natural gas furnace. Pick your state to load its average residential electricity and
      natural gas prices and its climate normals, then adjust efficiency, heating load, installation cost and incentives.
      Results include annual and 10-year operating cost, the break-even electricity-to-gas price ratio, CO₂ emissions,
      simple payback and a 10-year total cost of ownership.</p>

      <h2>Who runs it</h2>
      <p>This site is an independent project maintained in a public GitHub repository:
      <a href="{REPO_URL}" rel="noopener" target="_blank">github.com/eugeneytkim-web/us-energy-calc</a>.
      It is <strong>not affiliated with, endorsed by, or sponsored by</strong> the U.S. Energy Information Administration
      (EIA), NOAA, the U.S. Environmental Protection Agency (EPA), ENERGY STAR, DSIRE or any utility or manufacturer.</p>

      <h2>Data and methodology</h2>
      <ul>
        <li><strong>Electricity:</strong> EIA Electric Power Annual, Table 2.10 — average residential price by state,
        {esc(dates['elec_period_label'])} (final annual data, released {esc(dates['elec_release'] or 'annually')}).</li>
        <li><strong>Natural gas:</strong> EIA Natural Gas Prices — average residential price by state,
        {esc(dates['gas_period_label'])} (released {esc(dates['gas_release'] or 'annually')}), converted from $/Mcf to
        $/therm at 1,037 Btu/cf.</li>
        <li><strong>Same period for both fuels:</strong> both prices are calendar-year {esc(dates['gas_year'])} annual state
        averages, so electricity and natural gas are compared on the same period.</li>
        <li><strong>Climate:</strong> NOAA NCEI {esc(str(dates['hdd_period']))} heating degree days (base 65 °F).</li>
        <li><strong>Emission factors:</strong> EIA U.S. Electricity Profile 2024 (785 lb CO₂/MWh) and EPA GHG Emission
        Factors Hub 2025 (53.06 kg CO₂/MMBtu).</li>
      </ul>
      <p>All equations, assumptions, limitations and the update log are documented on the
      <a href="methodology.html">methodology page</a>. Data was last checked on {esc(dates['fetched_date'])} and is
      refreshed automatically on the 1st of each month (next scheduled update: {esc(dates['next_update_label'])}).</p>

      <h2>Editorial independence and funding</h2>
      <p>This calculator currently has <strong>no advertising, no affiliate links and no lead-referral partners</strong>.
      No company pays for a placement, a recommendation or a ranking. If partner links are added in the future, they will be
      clearly labeled as sponsored or affiliate links, and they will never change the calculated results or which option the
      calculator shows as cheaper.</p>

      <h2>Corrections and contact</h2>
      <p>The calculator is an educational estimate, not a quote, energy audit or professional advice. If you find an error,
      have a data question or want to suggest an improvement, please open an issue in the public repository:
      <a href="{ISSUES_URL}" rel="noopener" target="_blank">github.com/eugeneytkim-web/us-energy-calc/issues</a>.
      Please do not include sensitive personal information in a public issue.</p>

      <p class="small">{data_note(dates)}</p>
      <p class="small">See also <a href="privacy.html">Privacy policy</a>.</p>
      {disclaimer()}
    </div>
  </section>
</main>
""" + site_footer("", dates)


def render_privacy(ds: dict, dates: dict) -> str:
    title = "Privacy Policy — Heat Pump vs. Gas Furnace Calculator"
    desc = ("Privacy policy for this static heat pump vs. gas furnace calculator: calculations run in your browser, "
            "the site sets no cookies, runs no analytics and does not collect the values you enter.")
    head = page_head(title, desc, "/privacy.html", "", [_page_crumb("Privacy", "/privacy.html")])
    return head + site_header("", "") + f"""<main id="main">
  <section class="hero">
    <div class="wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="index.html">Home</a><span>›</span>Privacy</nav>
      <p class="eyebrow">Privacy</p>
      <h1>Privacy policy</h1>
      <p class="lede">Short version: the calculator runs entirely in your browser. We do not collect, store or sell the
      numbers you enter, and this site sets no cookies and runs no analytics or advertising scripts.</p>
      <p class="small">Last updated: {esc(dates['built_date'])}</p>
    </div>
  </section>

  <section class="section">
    <div class="wrap prose">
      <h2>What we collect</h2>
      <p><strong>Nothing you type into the calculator.</strong> All calculations are performed locally in your browser by
      JavaScript files served from this website. The state, prices, efficiency values, bill amounts, installation costs
      and incentives you enter are not sent to our servers or to any third party. We do not have user accounts, and we do
      not ask for your name, email address, address or payment information.</p>

      <h2>Cookies and analytics</h2>
      <p>This site sets <strong>no cookies</strong> and currently uses <strong>no analytics, tracking pixels, advertising
      networks or third-party embeds</strong> (no external fonts, scripts or CDNs). Nothing is stored in your browser's
      local storage or session storage by the calculator.</p>

      <h2>Share links</h2>
      <p>The “Copy summary &amp; share link” button runs only when you click it. It builds a text summary and a link that
      contains your calculator inputs as URL parameters (for example, the electricity price and state) and copies them to
      your device's clipboard. Nothing is uploaded. If you share that link, the recipient can see the values in it, and
      opening a link simply pre-fills the calculator in the recipient's browser.</p>

      <h2>Hosting and server logs</h2>
      <p>This is a static site hosted on GitHub Pages (GitHub, Inc.). Like any website host, GitHub may process standard
      request information such as IP address, browser type and the page requested in order to deliver the site securely
      and reliably. We do not use those logs to identify individual visitors. See the
      <a href="{GITHUB_PRIVACY_URL}" rel="noopener" target="_blank">GitHub General Privacy Statement</a> for details.</p>

      <h2>Links to other websites</h2>
      <p>We link to official sources such as the U.S. Energy Information Administration (EIA), NOAA, EPA, ENERGY STAR,
      DSIRE and GitHub so you can verify data or find incentives. Those sites are operated by other organizations and
      have their own privacy policies; this policy applies only to this site.</p>

      <h2>Children's privacy</h2>
      <p>The site is a general-audience educational tool and does not knowingly collect personal information from anyone,
      including children.</p>

      <h2>Changes to this policy</h2>
      <p>If we add analytics, advertising, affiliate links or any other feature that processes personal information, we
      will update this page and disclose it clearly before that feature goes live. The “Last updated” date above shows
      the current version.</p>

      <h2>Contact</h2>
      <p>Questions about this policy can be raised through the public repository:
      <a href="{ISSUES_URL}" rel="noopener" target="_blank">github.com/eugeneytkim-web/us-energy-calc/issues</a>.
      See also <a href="about.html">About this calculator</a>.</p>
    </div>
  </section>
  <section class="section">
    <div class="wrap prose">
      {disclaimer()}
    </div>
  </section>
</main>
""" + site_footer("", dates)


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
    urls.append(("/about.html", "0.3"))
    urls.append(("/privacy.html", "0.3"))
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
    (DIST_DIR / "about.html").write_text(render_about(ds, dates), encoding="utf-8")
    (DIST_DIR / "privacy.html").write_text(render_privacy(ds, dates), encoding="utf-8")

    # crawler files
    (DIST_DIR / "sitemap.xml").write_text(render_sitemap(ds, dates), encoding="utf-8")
    (DIST_DIR / "robots.txt").write_text(render_robots(), encoding="utf-8")
    # Cloudflare Pages / GitHub Pages 404
    (DIST_DIR / "404.html").write_text(
        page_head("Page not found", "The page you requested does not exist on this site. Use the calculator or browse heating cost results by state.", "/404.html", BASE_PATH, noindex=True)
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
        "sitemap_urls": len(ds["states"]) + 5,
        "verification_files": verification_files,
        "site_url": SITE_URL,
        "fetched_at": ds["meta"]["fetched_at"],
    }
    return summary


if __name__ == "__main__":
    s = build()
    print(json.dumps(s, indent=2, ensure_ascii=False))
    print("Build OK:", s["pages_html"], "HTML pages (", s["state_pages"], "state pages )")
