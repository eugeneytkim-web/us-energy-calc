#!/usr/bin/env python3
"""
Fetch state-level residential energy data for the Heat Pump vs Gas Furnace calculator.

Data collected (United States, 50 states + District of Columbia):
  1. Residential electricity price, cents per kWh — CALENDAR-YEAR ANNUAL AVERAGE (latest full year: 2025)
       - EIA Electric Power Annual, Table 2.10 "Average Price of Electricity to Ultimate Customers by End-Use
         Sector, by State" (Residential column; final annual data, 2025 and 2024 columns)
       - Live source: https://www.eia.gov/electricity/annual/table.php?t=epa_02_10.html
       - If EIA_API_KEY is set: EIA Open Data API v2 (electricity/retail-sales, sectorid=RES, frequency=annual)
  2. Residential natural gas price, dollars per thousand cubic feet (Mcf) — CALENDAR-YEAR ANNUAL AVERAGE (2025)
       - EIA Natural Gas Prices, "Average Residential Price" by state, annual
       - Live source: https://www.eia.gov/dnav/ng/ng_pri_sum_a_EPG0_PRS_DMCF_a.htm
       - If EIA_API_KEY is set: EIA Open Data API v2 (natural-gas/pri/sum, process=PRS, frequency=annual)
       - Converted to $/therm: $/Mcf / 10.37   (EIA: 1 Mcf = 1.037 MMBtu = 10.37 therms at 1,037 Btu/cf;
         https://www.eia.gov/tools/faqs/faq.php?id=45)
  Both prices use the SAME calendar year (annual averages) so the comparison is not distorted by
  mixing a single month of electricity prices with a full year of natural gas prices. build_dataset()
  refuses to save the dataset when the two periods differ.
  3. Heating Degree Days (HDD, base 65 °F), 1991-2020 climate normals
       - NOAA NCEI Climate at a Glance, statewide annual HDD (48 contiguous states), base-period average
       - For DC, AK, HI (not published in Climate at a Glance): NOAA NCEI 1991-2020 U.S. Climate Normals
         at a representative station (ANN-HTDD-NORMAL): Reagan National Airport (DC), Anchorage (AK), Lihue (HI).

No third-party packages are used (Python standard library only).

Usage:
  python3 scripts/fetch_eia_rates.py                 # uses EIA_API_KEY if set, else public EIA tables
  python3 scripts/fetch_eia_rates.py --force-public  # ignore EIA_API_KEY and use public HTML tables
  python3 scripts/fetch_eia_rates.py --out data/state_rates.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "identity",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

# --------------------------------------------------------------------------------------
# Constants (also mirrored in scripts/calc.py and site_assets/calc-core.js)
# --------------------------------------------------------------------------------------
BTU_PER_KWH = 3412          # 1 kWh = 3,412 Btu (EIA standard)
BTU_PER_THERM = 100_000     # 1 therm = 100,000 Btu
BTU_PER_CF = 1037           # EIA 2025 U.S. average heat content of delivered natural gas, Btu/cf
THERMS_PER_MCF = BTU_PER_CF * 1000 / BTU_PER_THERM  # 10.37 therms per Mcf

# Emission factors (documented on the methodology page)
ELEC_CO2_LB_PER_KWH = 0.785   # EIA U.S. Electricity Profile 2024: 785 lb CO2/MWh
ELEC_CO2_KG_PER_KWH = round(ELEC_CO2_LB_PER_KWH * 0.45359237, 4)  # 0.356 kg/kWh
GAS_CO2_KG_PER_MMBTU = 53.06  # EPA GHG Emission Factors Hub 2025, Table 1 (natural gas)
GAS_CO2_KG_PER_THERM = round(GAS_CO2_KG_PER_MMBTU / 10.0, 4)      # 5.306 kg/therm

# Source documents
URL_EPA_02_10 = "https://www.eia.gov/electricity/annual/table.php?t=epa_02_10.html"
URL_EPA_HOME = "https://www.eia.gov/electricity/annual/"
URL_NG_ANNUAL = "https://www.eia.gov/dnav/ng/ng_pri_sum_a_EPG0_PRS_DMCF_a.htm"
URL_NOAA_HDD = (
    "https://www.ncei.noaa.gov/access/monitoring/climate-at-a-glance/statewide/time-series/"
    "{code}/hdd/12/12/1991-2020/data.json?base_prd=true&begbaseyear=1991&endbaseyear=2020"
)
URL_NCEI_NORMALS = (
    "https://www.ncei.noaa.gov/access/services/data/v1?dataset=normals-annualseasonal"
    "&stations={station}&startDate=2010-01-01&endDate=2010-12-31&format=json"
)
URL_NCEI_STATIONS = "https://www.ncei.noaa.gov/pub/data/ghcn/daily/ghcnd-stations.txt"

# --------------------------------------------------------------------------------------
# State master list
#   noaa_code: state code used by NOAA Climate at a Glance (1-48 = lower 48 alphabetical)
#   HDD for DC (49), AK (50), HI (51) are not in that dataset -> station normals (see HDD_OVERRIDES)
# --------------------------------------------------------------------------------------
STATES = [
    # (postal, name, slug, census_region, census_division, noaa_code)
    ("AL", "Alabama", "alabama", "South", "East South Central", 1),
    ("AK", "Alaska", "alaska", "West", "Pacific Noncontiguous", 50),
    ("AZ", "Arizona", "arizona", "West", "Mountain", 2),
    ("AR", "Arkansas", "arkansas", "South", "West South Central", 3),
    ("CA", "California", "california", "West", "Pacific Contiguous", 4),
    ("CO", "Colorado", "colorado", "West", "Mountain", 5),
    ("CT", "Connecticut", "connecticut", "Northeast", "New England", 6),
    ("DE", "Delaware", "delaware", "South", "South Atlantic", 7),
    ("DC", "District of Columbia", "district-of-columbia", "South", "South Atlantic", 49),
    ("FL", "Florida", "florida", "South", "South Atlantic", 8),
    ("GA", "Georgia", "georgia", "South", "South Atlantic", 9),
    ("HI", "Hawaii", "hawaii", "West", "Pacific Noncontiguous", 51),
    ("ID", "Idaho", "idaho", "West", "Mountain", 10),
    ("IL", "Illinois", "illinois", "Midwest", "East North Central", 11),
    ("IN", "Indiana", "indiana", "Midwest", "East North Central", 12),
    ("IA", "Iowa", "iowa", "Midwest", "West North Central", 13),
    ("KS", "Kansas", "kansas", "Midwest", "West North Central", 14),
    ("KY", "Kentucky", "kentucky", "South", "East South Central", 15),
    ("LA", "Louisiana", "louisiana", "South", "West South Central", 16),
    ("ME", "Maine", "maine", "Northeast", "New England", 17),
    ("MD", "Maryland", "maryland", "South", "South Atlantic", 18),
    ("MA", "Massachusetts", "massachusetts", "Northeast", "New England", 19),
    ("MI", "Michigan", "michigan", "Midwest", "East North Central", 20),
    ("MN", "Minnesota", "minnesota", "Midwest", "West North Central", 21),
    ("MS", "Mississippi", "mississippi", "South", "East South Central", 22),
    ("MO", "Missouri", "missouri", "Midwest", "West North Central", 23),
    ("MT", "Montana", "montana", "West", "Mountain", 24),
    ("NE", "Nebraska", "nebraska", "Midwest", "West North Central", 25),
    ("NV", "Nevada", "nevada", "West", "Mountain", 26),
    ("NH", "New Hampshire", "new-hampshire", "Northeast", "New England", 27),
    ("NJ", "New Jersey", "new-jersey", "Northeast", "Middle Atlantic", 28),
    ("NM", "New Mexico", "new-mexico", "West", "Mountain", 29),
    ("NY", "New York", "new-york", "Northeast", "Middle Atlantic", 30),
    ("NC", "North Carolina", "north-carolina", "South", "South Atlantic", 31),
    ("ND", "North Dakota", "north-dakota", "Midwest", "West North Central", 32),
    ("OH", "Ohio", "ohio", "Midwest", "East North Central", 33),
    ("OK", "Oklahoma", "oklahoma", "South", "West South Central", 34),
    ("OR", "Oregon", "oregon", "West", "Pacific Contiguous", 35),
    ("PA", "Pennsylvania", "pennsylvania", "Northeast", "Middle Atlantic", 36),
    ("RI", "Rhode Island", "rhode-island", "Northeast", "New England", 37),
    ("SC", "South Carolina", "south-carolina", "South", "South Atlantic", 38),
    ("SD", "South Dakota", "south-dakota", "Midwest", "West North Central", 39),
    ("TN", "Tennessee", "tennessee", "South", "East South Central", 40),
    ("TX", "Texas", "texas", "South", "West South Central", 41),
    ("UT", "Utah", "utah", "West", "Mountain", 42),
    ("VT", "Vermont", "vermont", "Northeast", "New England", 43),
    ("VA", "Virginia", "virginia", "South", "South Atlantic", 44),
    ("WA", "Washington", "washington", "West", "Pacific Contiguous", 45),
    ("WV", "West Virginia", "west-virginia", "South", "South Atlantic", 46),
    ("WI", "Wisconsin", "wisconsin", "Midwest", "East North Central", 47),
    ("WY", "Wyoming", "wyoming", "West", "Mountain", 48),
]

# Land-border neighbours (postal codes) used for internal links on state pages.
NEIGHBORS = {
    "AL": ["FL", "GA", "MS", "TN"], "AK": [], "AZ": ["CA", "CO", "NV", "NM", "UT"],
    "AR": ["LA", "MS", "MO", "OK", "TN", "TX"], "CA": ["AZ", "NV", "OR"],
    "CO": ["AZ", "KS", "NE", "NM", "OK", "UT", "WY"], "CT": ["MA", "NY", "RI"],
    "DE": ["MD", "NJ", "PA"], "DC": ["MD", "VA"], "FL": ["AL", "GA"],
    "GA": ["AL", "FL", "NC", "SC", "TN"], "HI": [], "ID": ["MT", "NV", "OR", "UT", "WA", "WY"],
    "IL": ["IN", "IA", "KY", "MI", "MO", "WI"], "IN": ["IL", "KY", "MI", "OH"],
    "IA": ["IL", "MN", "MO", "NE", "SD", "WI"], "KS": ["CO", "MO", "NE", "OK"],
    "KY": ["IL", "IN", "MO", "OH", "TN", "VA", "WV"], "LA": ["AR", "MS", "TX"],
    "ME": ["NH"], "MD": ["DE", "DC", "PA", "VA", "WV"], "MA": ["CT", "NH", "NY", "RI", "VT"],
    "MI": ["IL", "IN", "OH", "WI"], "MN": ["IA", "ND", "SD", "WI"],
    "MS": ["AL", "AR", "LA", "TN"], "MO": ["AR", "IL", "IA", "KS", "KY", "NE", "OK", "TN"],
    "MT": ["ID", "ND", "SD", "WY"], "NE": ["CO", "IA", "KS", "MO", "SD", "WY"],
    "NV": ["AZ", "CA", "ID", "OR", "UT"], "NH": ["ME", "MA", "VT"], "NJ": ["DE", "NY", "PA"],
    "NM": ["AZ", "CO", "OK", "TX", "UT"], "NY": ["CT", "MA", "NJ", "PA", "VT"],
    "NC": ["GA", "SC", "TN", "VA"], "ND": ["MN", "MT", "SD"], "OH": ["IN", "KY", "MI", "PA", "WV"],
    "OK": ["AR", "CO", "KS", "MO", "NM", "TX"], "OR": ["CA", "ID", "NV", "WA"],
    "PA": ["DE", "MD", "NJ", "NY", "OH", "VA", "WV"], "RI": ["CT", "MA"], "SC": ["GA", "NC"],
    "SD": ["IA", "MN", "MT", "NE", "ND", "WY"], "TN": ["AL", "AR", "GA", "KY", "MS", "MO", "NC", "VA"],
    "TX": ["AR", "LA", "NM", "OK"], "UT": ["AZ", "CO", "ID", "NV", "NM", "WY"],
    "VT": ["MA", "NH", "NY"], "VA": ["DC", "KY", "MD", "NC", "PA", "TN", "WV"],
    "WA": ["ID", "OR"], "WV": ["KY", "MD", "OH", "PA", "VA"],
    "WI": ["IA", "IL", "MI", "MN"], "WY": ["CO", "ID", "MT", "NE", "SD", "UT"],
}

# HDD for the three jurisdictions NOAA Climate at a Glance does not publish.
# Source: NOAA NCEI 1991-2020 U.S. Climate Normals, annual heating degree days (base 65 °F),
# station ANN-HTDD-NORMAL. Values below are used only if the live NCEI request fails.
HDD_OVERRIDES = {
    "DC": {
        "station": "USW00013743",
        "station_name": "Washington Reagan National Airport (Arlington, VA) - nearest official station",
        "fallback": 4030,
    },
    "AK": {
        "station": "USW00026451",
        "station_name": "Anchorage Ted Stevens International Airport",
        "fallback": 10194,
    },
    "HI": {
        "station": "USW00022536",
        "station_name": "Lihue Airport, Kauai",
        "fallback": 1,
        "note": "NOAA Climate at a Glance does not publish statewide HDD for Hawaii. Heating degree days are "
                "negligible in Hawaii's tropical climate; the value shown is the 1991-2020 climate normal at "
                "Lihue, Kauai (the only Hawaii station in the normals with a measurable HDD value).",
    },
}

MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}


# --------------------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------------------
def http_get(url: str, *, accept_json: bool = False, retries: int = 3, timeout: int = 45) -> bytes:
    headers = dict(HEADERS)
    if accept_json:
        headers["Accept"] = "application/json,*/*"
        headers["Sec-Fetch-Dest"] = "empty"
        headers.pop("Upgrade-Insecure-Requests", None)
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001 - retried below, then surfaced
            last_err = exc
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"GET failed after {retries} attempts: {url} ({last_err})")


# --------------------------------------------------------------------------------------
# HTML parsers
# --------------------------------------------------------------------------------------
class SimpleTableParser(HTMLParser):
    """Collect every HTML table's rows as plain text cells (used for EIA annual tables)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._stack: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._stack.append([])
        elif tag == "tr" and self._stack:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None and self._stack:
            self._stack[-1].append(self._row)
            self._row = None
        elif tag == "table" and self._stack:
            self.tables.append(self._stack.pop())

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


class NgAnnualParser(HTMLParser):
    """Extract rows from EIA Natural Gas 'Average Residential Price' annual dnav table."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.years: list[str] = []
        self.rows: list[dict] = []
        self._in_row = False
        self._tr_depth = 0
        self._row: dict = {}
        self._capture: str | None = None  # 'name' | 'value'
        self._buf: list[str] = []
        self._in_series5 = False

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        cls = d.get("class") or ""
        if tag == "th" and "Series5" in cls:
            self._in_series5 = True
            self._buf = []
        elif tag == "tr" and "DataRow" in cls and not self._in_row:
            self._in_row = True
            self._tr_depth = 1
            self._row = {"name": None, "values": []}
        elif self._in_row and tag == "tr":
            # nested row inside the DataStub cell's inner table
            self._tr_depth += 1
        elif self._in_row and tag == "td":
            if "DataStub1" in cls:
                self._capture = "name"
                self._buf = []
            elif self._tr_depth == 1 and ("DataB" in cls or "Current2" in cls):
                self._capture = "value"
                self._buf = []

    def handle_endtag(self, tag):
        if tag == "th" and self._in_series5:
            self.years.append("".join(self._buf).strip())
            self._in_series5 = False
        elif tag == "td" and self._capture == "name":
            self._row["name"] = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            self._capture = None
        elif tag == "td" and self._capture == "value":
            self._row["values"].append(re.sub(r"\s+", " ", "".join(self._buf)).strip())
            self._capture = None
        elif tag == "tr" and self._in_row:
            self._tr_depth -= 1
            if self._tr_depth == 0:
                if self._row.get("name"):
                    self.rows.append(self._row)
                self._in_row = False
                self._row = {}

    def handle_data(self, data):
        if self._capture or self._in_series5:
            self._buf.append(data)


# --------------------------------------------------------------------------------------
# Fetchers: public HTML tables (no API key)
# --------------------------------------------------------------------------------------
def fetch_electricity_public(raw_dir: Path) -> dict:
    """Residential electricity price by state, calendar-year annual average.

    Source: EIA Electric Power Annual, Table 2.10 (final data, latest year and prior year columns).
    """
    html = http_get(URL_EPA_02_10).decode("utf-8", "ignore")
    (raw_dir / "epa_02_10.html").write_text(html, encoding="utf-8")

    m_year = re.search(r"With Data for (\d{4})", html)
    if not m_year:
        raise ValueError("Could not determine the data year from EIA Electric Power Annual Table 2.10")
    period = m_year.group(1)
    prev_period = str(int(period) - 1)

    p = SimpleTableParser()
    p.feed(html)
    # The state table is the one containing an "Alabama" row and the Residential header.
    state_tables = [t for t in p.tables if any(r and r[0] == "Alabama" for r in t)]
    if not state_tables:
        raise ValueError("Could not find the state table in EIA Electric Power Annual Table 2.10")
    rows = state_tables[0]

    header_text = " ".join(" ".join(r) for r in rows[:6])
    if "Residential" not in header_text or f"Year {period}" not in header_text:
        raise ValueError("Unexpected Table 2.10 layout: Residential / Year columns not found")

    def to_float(cell: str):
        return float(cell) if cell not in ("--", "NA", "W", "", "(s)", "NM") else None

    by_name: dict[str, dict] = {}
    valid_names = {s[1] for s in STATES} | {"U.S. Total"}
    for r in rows:
        if len(r) < 2:
            continue
        name = r[0]
        if name not in valid_names:
            continue  # census division rows, headers
        try:
            cur = to_float(r[1])   # Residential, Year {period}
            prev = to_float(r[2])  # Residential, Year {prev_period}
        except (ValueError, IndexError):
            continue
        by_name[name] = {"elec_cents_kwh": cur, "elec_prev_cents_kwh": prev}

    missing = [s[1] for s in STATES if s[1] not in by_name or by_name[s[1]]["elec_cents_kwh"] is None]
    if missing:
        raise ValueError(f"Table 2.10 is missing residential electricity prices for: {', '.join(missing)}")
    if "U.S. Total" not in by_name or by_name["U.S. Total"]["elec_cents_kwh"] is None:
        raise ValueError("Table 2.10 is missing the U.S. Total row")

    m_rel = re.search(
        r'Release Date:\s*</span>\s*<span class="date">\s*([A-Z][a-z]+ \d{1,2}, \d{4})',
        html,
    )
    if not m_rel:
        m_rel = re.search(r"Release Date:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", re.sub(r"<[^>]+>", " ", html))
    release = re.sub(r"\s+", " ", m_rel.group(1)).strip() if m_rel else None

    return {
        "period": period,
        "prev_period": prev_period,
        "release_date": release,
        "rows": by_name,
        "method": "EIA Electric Power Annual Table 2.10 (public HTML table, annual final data)",
    }


def fetch_gas_public(raw_dir: Path) -> dict:
    html = http_get(URL_NG_ANNUAL).decode("utf-8", "ignore")
    (raw_dir / "ng_pri_sum_annual.html").write_text(html, encoding="utf-8")

    p = NgAnnualParser()
    p.feed(html)
    years = [y for y in p.years if y.isdigit()]
    if not years:
        raise ValueError("Could not read year columns from EIA natural gas annual table")
    latest_year = max(years)

    prev_year = str(int(latest_year) - 1)
    by_name: dict[str, dict] = {}
    for row in p.rows:
        name = row["name"]
        if name not in ("U.S.", "U.S. Total") and name not in {s[1] for s in STATES}:
            continue
        # values align with the year columns (latest year is the last numeric column)
        vals = row["values"][-len(years):]
        shown = dict(zip(years, vals))
        raw = shown.get(latest_year)
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        try:
            prev_v = float(shown.get(prev_year)) if shown.get(prev_year) not in (None, "NA", "W", "--", "") else None
        except (TypeError, ValueError):
            prev_v = None
        key = "U.S. Total" if name.startswith("U.S.") else name
        by_name[key] = {"gas_usd_mcf": v, "gas_prev_usd_mcf": prev_v}

    missing = [s[1] for s in STATES if s[1] not in by_name]
    if missing:
        raise ValueError(f"Natural gas annual table is missing: {', '.join(missing)}")

    m = re.search(r"Release Date:\s*([0-9/]+)", html)
    release = m.group(1).strip() if m else None

    return {
        "period": latest_year,
        "prev_period": prev_year,
        "release_date": release,
        "rows": by_name,
        "method": "EIA Natural Gas Prices - Average Residential Price by State, Annual (public HTML table)",
    }


# --------------------------------------------------------------------------------------
# Fetchers: EIA Open Data API v2 (with EIA_API_KEY)
# --------------------------------------------------------------------------------------
def _api_json(url: str, params: dict) -> dict:
    q = urllib.parse.urlencode(params, doseq=True)
    body = http_get(f"{url}?{q}", accept_json=True)
    return json.loads(body.decode("utf-8"))


def fetch_electricity_api(api_key: str) -> dict:
    """Electricity retail price (residential), calendar-year annual average, per state, via EIA API v2."""
    url = "https://api.eia.gov/v2/electricity/retail-sales/data/"
    params = {
        "api_key": api_key,
        "frequency": "annual",
        "data[0]": "price",
        "facets[sectorid][]": "RES",
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 5000,
    }
    payload = _api_json(url, params)
    rows = payload.get("response", {}).get("data", [])
    if not rows:
        raise ValueError("EIA API returned no electricity rows")

    latest: dict[str, tuple[str, float]] = {}
    history: dict[str, dict[str, float]] = {}
    for r in rows:
        st = r.get("stateid")
        per = r.get("period")
        price = r.get("price")
        if not st or not per or price in (None, ""):
            continue
        history.setdefault(st, {})[per] = float(price)
    for st, per_map in history.items():
        per = max(per_map)
        latest[st] = (per, per_map[per])

    periods = sorted({p for p, _ in latest.values()})
    period = periods[-1] if periods else None
    prev_period = str(int(period) - 1) if period else None

    by_name: dict[str, dict] = {}
    for postal, name, *_ in STATES:
        if postal in latest:
            per, cur = latest[postal]
            prev = history[postal].get(prev_period) if prev_period else None
            by_name[name] = {"elec_cents_kwh": round(cur, 2), "elec_prev_cents_kwh": prev}
    if "US" in history:
        per = max(history["US"])
        cur = history["US"][per]
        prev = history["US"].get(prev_period)
        by_name["U.S. Total"] = {"elec_cents_kwh": round(cur, 2), "elec_prev_cents_kwh": prev}

    return {
        "period": period,
        "prev_period": prev_period,
        "release_date": None,
        "rows": by_name,
        "method": "EIA Open Data API v2 - electricity/retail-sales (sectorid=RES, data=price, annual)",
    }


def fetch_gas_api(api_key: str) -> dict:
    """Residential natural gas price, annual, per state, via EIA API v2 (natural-gas/pri/sum, process PRS)."""
    url = "https://api.eia.gov/v2/natural-gas/pri/sum/data/"
    params = {
        "api_key": api_key,
        "frequency": "annual",
        "data[0]": "value",
        "facets[process][]": "PRS",
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 5000,
    }
    payload = _api_json(url, params)
    rows = payload.get("response", {}).get("data", [])
    if not rows:
        raise ValueError("EIA API returned no natural gas rows")

    series: dict[str, dict[str, float]] = {}
    for r in rows:
        area = (r.get("duoarea") or "").upper()
        per = r.get("period")
        val = r.get("value")
        if not area or not per or val in (None, ""):
            continue
        series.setdefault(area, {})[str(per)] = float(val)

    by_name: dict[str, dict] = {}
    for postal, name, *_ in STATES:
        area = "S" + postal
        if area in series:
            per = max(series[area])
            prev = series[area].get(str(int(per) - 1))
            by_name[name] = {"gas_usd_mcf": series[area][per], "gas_prev_usd_mcf": prev}
    period = None
    if "NUS" in series:
        period = max(series["NUS"])
        by_name["U.S. Total"] = {"gas_usd_mcf": series["NUS"][period],
                                "gas_prev_usd_mcf": series["NUS"].get(str(int(period) - 1))}
    if not period:
        years = [max(v) for v in series.values() if v]
        period = max(years) if years else None

    return {
        "period": period,
        "prev_period": str(int(period) - 1) if period else None,
        "release_date": None,
        "rows": by_name,
        "method": "EIA Open Data API v2 - natural-gas/pri/sum (process=PRS, annual)",
    }


# --------------------------------------------------------------------------------------
# HDD (NOAA)
# --------------------------------------------------------------------------------------
def fetch_hdd(raw_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    raw_dump: dict[str, object] = {}

    for postal, name, _slug, _reg, _div, code in STATES:
        if postal in HDD_OVERRIDES:
            continue
        url = URL_NOAA_HDD.format(code=code)
        try:
            data = json.loads(http_get(url, accept_json=True).decode("utf-8"))
            desc = data.get("description", {})
            vals = [v.get("value") for v in data.get("data", {}).values()
                    if isinstance(v, dict) and isinstance(v.get("value"), (int, float))]
            avg = desc.get("base_period_average")
            if not isinstance(avg, (int, float)):
                avg = sum(vals) / len(vals) if vals else None
            if avg is None:
                raise ValueError("no base period average")
            out[postal] = {
                "hdd": int(round(avg)),
                "hdd_source": "NOAA NCEI Climate at a Glance - statewide annual HDD, 1991-2020 base period average",
                "hdd_station": None,
            }
            raw_dump[name] = {"code": code, "title": desc.get("title"),
                              "base_period_average": desc.get("base_period_average"),
                              "years": len(vals)}
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"NOAA HDD fetch failed for {name} (code {code}): {exc}") from exc
        time.sleep(0.2)

    # DC / AK / HI: 1991-2020 station normals (NOAA Climate at a Glance does not publish HDD for them)
    for postal, cfg in HDD_OVERRIDES.items():
        name = next(s[1] for s in STATES if s[0] == postal)
        station = cfg.get("station")
        value = cfg["fallback"]
        source = "NOAA NCEI 1991-2020 U.S. Climate Normals (station monthly/annual normals)"
        if station:
            try:
                url = URL_NCEI_NORMALS.format(station=station)
                recs = json.loads(http_get(url, accept_json=True).decode("utf-8"))
                v = float(recs[0]["ANN-HTDD-NORMAL"])
                if v > 0:
                    value = int(round(v))
                    raw_dump[name] = {"station": station, "ANN-HTDD-NORMAL": v}
            except Exception as exc:  # noqa: BLE001
                print(f"WARN: NCEI normals fetch failed for {postal}; using fallback {value}: {exc}",
                      file=sys.stderr)
        out[postal] = {
            "hdd": value,
            "hdd_source": source + (f" - {cfg['station_name']}" if cfg.get("station_name") else ""),
            "hdd_station": station,
        }
        if cfg.get("note"):
            out[postal]["hdd_note"] = cfg["note"]

    (raw_dir / "noaa_hdd_1991_2020.json").write_text(
        json.dumps(raw_dump, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


# --------------------------------------------------------------------------------------
# Assembly & validation
# --------------------------------------------------------------------------------------
def build_dataset(elec: dict, gas: dict, hdd: dict[str, dict], *, api_used: bool) -> dict:
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elec_period = str(elec["period"])
    gas_period = str(gas["period"])
    if elec_period != gas_period:
        raise ValueError(
            f"Period mismatch: electricity is '{elec_period}' but natural gas is '{gas_period}'. "
            "Both prices must cover the same calendar year (annual averages); refusing to save mismatched data."
        )
    states = []
    for postal, name, slug, region, division, _code in STATES:
        e = elec["rows"].get(name)
        g = gas["rows"].get(name)
        if not e or e.get("elec_cents_kwh") is None:
            raise ValueError(f"Missing electricity price for {name}")
        if not g or g.get("gas_usd_mcf") is None:
            raise ValueError(f"Missing natural gas price for {name}")
        if postal not in hdd:
            raise ValueError(f"Missing HDD for {name}")
        mcf = g["gas_usd_mcf"]
        states.append({
            "postal": postal,
            "name": name,
            "slug": slug,
            "region": region,
            "division": division,
            "elec_cents_kwh": e["elec_cents_kwh"],
            "elec_prev_cents_kwh": e.get("elec_prev_cents_kwh"),
            "gas_usd_mcf": mcf,
            "gas_usd_therm": round(mcf / THERMS_PER_MCF, 4),
            "gas_prev_usd_mcf": g.get("gas_prev_usd_mcf"),
            "hdd": hdd[postal]["hdd"],
            "hdd_source": hdd[postal]["hdd_source"],
            "hdd_station": hdd[postal]["hdd_station"],
            **({"hdd_note": hdd[postal]["hdd_note"]} if "hdd_note" in hdd[postal] else {}),
            "neighbors": NEIGHBORS[postal],
        })

    # ---- validation ----
    assert len(states) == 51, f"expected 51 jurisdictions, got {len(states)}"
    for s in states:
        if not (5 <= s["elec_cents_kwh"] <= 90):
            raise ValueError(f"electricity price out of range: {s['name']} {s['elec_cents_kwh']}")
        if not (3 <= s["gas_usd_mcf"] <= 90):
            raise ValueError(f"gas price out of range: {s['name']} {s['gas_usd_mcf']}")
        if not (0 <= s["hdd"] <= 12000):
            raise ValueError(f"HDD out of range: {s['name']} {s['hdd']}")
        if s["elec_prev_cents_kwh"] is not None and not (3 <= s["elec_prev_cents_kwh"] <= 90):
            raise ValueError(f"previous-year electricity price out of range: {s['name']}")
        if s["gas_prev_usd_mcf"] is not None and not (3 <= s["gas_prev_usd_mcf"] <= 90):
            raise ValueError(f"previous-year gas price out of range: {s['name']}")

    us_e = elec["rows"].get("U.S. Total", {})
    us_g = gas["rows"].get("U.S. Total", {})
    us_mcf = us_g.get("gas_usd_mcf")
    us_summary = {
        "elec_cents_kwh": us_e.get("elec_cents_kwh"),
        "elec_prev_cents_kwh": us_e.get("elec_prev_cents_kwh"),
        "gas_usd_mcf": us_mcf,
        "gas_usd_therm": round(us_mcf / THERMS_PER_MCF, 4) if us_mcf else None,
        "gas_prev_usd_mcf": us_g.get("gas_prev_usd_mcf"),
    }
    # Weighted HDD average is not meaningful; use a simple mean as a reference only.
    us_summary["hdd_mean"] = round(sum(s["hdd"] for s in states) / len(states))

    dataset = {
        "meta": {
            "title": "U.S. state residential electricity price, natural gas price and heating degree days",
            "fetched_at": fetched_at,
            "fetch_method": "EIA Open Data API v2 (EIA_API_KEY)" if api_used else "Public EIA HTML tables (no API key)",
            "period_alignment": f"Both electricity and natural gas are calendar-year {elec_period} annual state "
                                "residential averages from the U.S. EIA (final annual data).",
            "units": {
                "electricity": "cents per kWh (residential sector, annual average)",
                "gas_mcf": "dollars per thousand cubic feet (residential sector, annual average, nominal)",
                "gas_therm": "dollars per therm = $/Mcf / 10.37",
                "hdd": "heating degree days (base 65 F), annual",
            },
            "constants": {
                "btu_per_kwh": BTU_PER_KWH,
                "btu_per_therm": BTU_PER_THERM,
                "btu_per_cf_gas": BTU_PER_CF,
                "therms_per_mcf": round(THERMS_PER_MCF, 4),
                "elec_co2_lb_per_kwh": ELEC_CO2_LB_PER_KWH,
                "elec_co2_kg_per_kwh": ELEC_CO2_KG_PER_KWH,
                "gas_co2_kg_per_mmbtu": GAS_CO2_KG_PER_MMBTU,
                "gas_co2_kg_per_therm": GAS_CO2_KG_PER_THERM,
            },
            "sources": {
                "electricity": {
                    "name": "U.S. Energy Information Administration (EIA) - Electric Power Annual, Table 2.10",
                    "description": "Average Price of Electricity to Ultimate Customers by End-Use Sector, by State "
                                   "(Residential column, cents per kWh, calendar-year annual average; final data)",
                    "url": URL_EPA_02_10,
                    "period": elec_period,
                    "prev_period": elec.get("prev_period"),
                    "release_date": elec.get("release_date"),
                    "method": elec["method"],
                    "note": "Final annual data (Form EIA-861). Calendar-year state average for the residential sector.",
                },
                "natural_gas": {
                    "name": "U.S. Energy Information Administration (EIA) - Natural Gas Prices, "
                            "Average Residential Price by State (annual)",
                    "description": "Average price of natural gas sold to residential consumers, dollars per thousand "
                                   "cubic feet (calendar-year annual average); converted to $/therm at 1,037 Btu/cf "
                                   "(1 Mcf = 10.37 therms)",
                    "url": URL_NG_ANNUAL,
                    "period": gas_period,
                    "prev_period": gas.get("prev_period"),
                    "release_date": gas.get("release_date"),
                    "method": gas["method"],
                    "conversion_source": "https://www.eia.gov/tools/faqs/faq.php?id=45",
                    "note": "Annual average, nominal dollars. Includes commodity, delivery and other charges.",
                },
                "hdd": {
                    "name": "NOAA National Centers for Environmental Information (NCEI)",
                    "description": "Heating Degree Days (base 65 F), annual, 1991-2020 base period average. "
                                   "Statewide dataset for the 48 contiguous states; 1991-2020 U.S. Climate Normals "
                                   "at representative stations for DC, AK and HI (Lihue).",
                    "url": "https://www.ncei.noaa.gov/access/monitoring/climate-at-a-glance/",
                    "period": "1991-2020",
                },
                "emission_factors": {
                    "electricity": {
                        "value_lb_co2_per_kwh": ELEC_CO2_LB_PER_KWH,
                        "value_kg_co2_per_kwh": ELEC_CO2_KG_PER_KWH,
                        "source": "EIA U.S. Electricity Profile 2024 (785 lb CO2 per MWh = 0.785 lb/kWh)",
                        "url": "https://www.eia.gov/electricity/state/",
                    },
                    "natural_gas": {
                        "value_kg_co2_per_mmbtu": GAS_CO2_KG_PER_MMBTU,
                        "value_kg_co2_per_therm": GAS_CO2_KG_PER_THERM,
                        "source": "U.S. EPA GHG Emission Factors Hub (2025), Table 1 - Stationary Combustion",
                        "url": "https://www.epa.gov/climateleadership/ghg-emission-factors-hub",
                    },
                },
            },
        },
        "us_summary": us_summary,
        "states": states,
    }
    return dataset


def append_update_log(dataset: dict, path: Path) -> None:
    sha = hashlib.sha256(json.dumps(dataset["states"], sort_keys=True).encode()).hexdigest()[:16]
    entry = {
        "fetched_at": dataset["meta"]["fetched_at"],
        "fetch_method": dataset["meta"]["fetch_method"],
        "electricity_period": dataset["meta"]["sources"]["electricity"]["period"],
        "gas_period": dataset["meta"]["sources"]["natural_gas"]["period"],
        "states": len(dataset["states"]),
        "sha256_16": sha,
    }
    prev = None
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            try:
                prev = json.loads(lines[-1])
            except json.JSONDecodeError:
                prev = None
    if prev and prev.get("sha256_16") == sha and \
            prev.get("electricity_period") == entry["electricity_period"] and \
            prev.get("gas_period") == entry["gas_period"]:
        print("Update log: data unchanged since last fetch; no new log entry.")
        return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print("Update log: appended new entry.")


# --------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(DATA_DIR / "state_rates.json"), help="output JSON path")
    ap.add_argument("--force-public", action="store_true",
                    help="ignore EIA_API_KEY and fetch the public EIA HTML tables")
    ap.add_argument("--skip-hdd", action="store_true",
                    help="reuse HDD values from the existing output file (avoids NOAA requests)")
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out)
    api_key = os.environ.get("EIA_API_KEY", "").strip()
    api_used = bool(api_key) and not args.force_public

    print(f"\n[1/3] Fetching residential electricity prices ... ({'EIA API v2' if api_used else 'public HTML'})")
    elec = None
    if api_used:
        try:
            elec = fetch_electricity_api(api_key)
        except Exception as exc:  # noqa: BLE001
            print(f"WARN: EIA API electricity fetch failed ({exc}); falling back to public HTML", file=sys.stderr)
    if elec is None:
        elec = fetch_electricity_public(RAW_DIR)
        api_used = False
    print(f"      period={elec['period']} prev={elec.get('prev_period')} rows={len(elec['rows'])} "
          f"release={elec.get('release_date')}")

    time.sleep(1)
    print("[2/3] Fetching residential natural gas prices ...")
    gas = None
    if api_used:
        try:
            gas = fetch_gas_api(api_key)
        except Exception as exc:  # noqa: BLE001
            print(f"WARN: EIA API natural gas fetch failed ({exc}); falling back to public HTML", file=sys.stderr)
    if gas is None:
        gas = fetch_gas_public(RAW_DIR)
        api_used = False
    print(f"      period={gas['period']} prev={gas.get('prev_period')} rows={len(gas['rows'])} "
          f"release={gas.get('release_date')}")

    # Both prices must be the same calendar year (annual averages). If one source returned a
    # different year (for example a newer API release), fall back to the public tables for both.
    if str(elec["period"]) != str(gas["period"]):
        print(f"WARN: period mismatch (electricity {elec['period']} vs gas {gas['period']}); "
              "re-fetching both from the public EIA tables for a matched period", file=sys.stderr)
        elec = fetch_electricity_public(RAW_DIR)
        gas = fetch_gas_public(RAW_DIR)
        api_used = False

    print("[3/3] Fetching Heating Degree Days (NOAA NCEI) ...")
    if args.skip_hdd and out_path.exists():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        hdd = {s["postal"]: {"hdd": s["hdd"], "hdd_source": s["hdd_source"],
                             "hdd_station": s.get("hdd_station"),
                             **({"hdd_note": s["hdd_note"]} if "hdd_note" in s else {})}
               for s in prev["states"]}
        print("      reused HDD from existing output file")
    else:
        hdd = fetch_hdd(RAW_DIR)
    print(f"      states with HDD: {len(hdd)}")

    dataset = build_dataset(elec, gas, hdd, api_used=api_used)
    out_path.write_text(json.dumps(dataset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    append_update_log(dataset, DATA_DIR / "update_log.jsonl")

    print(f"Wrote {out_path} ({len(dataset['states'])} jurisdictions)")
    print("Sample: " + ", ".join(
        f"{s['postal']}: {s['elec_cents_kwh']} c/kWh, ${s['gas_usd_therm']}/therm, {s['hdd']} HDD"
        for s in dataset["states"] if s["postal"] in ("ME", "TX", "CA")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
