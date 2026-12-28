#!/usr/bin/env python3
"""
Reference calculation engine for the Heat Pump vs Gas Furnace calculator.

This module is the Python twin of `site_assets/calc-core.js` (used in the browser).
Both implement the exact same formulas; `scripts/test_calc.py` checks this module and
`scripts/verify_site.py` cross-checks the browser results against it.

Formulas and constants are documented on the site's methodology page.

Energy units
------------
  1 kWh  = 3,412 Btu
  1 therm = 100,000 Btu
  1 Mcf natural gas = 1.037 MMBtu = 10.37 therms  (EIA 2025 average heat content 1,037 Btu/cf)
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "state_rates.json"

# --- Constants (must match site_assets/calc-core.js and data/state_rates.json meta.constants) ---
BTU_PER_KWH = 3412
BTU_PER_THERM = 100_000
THERMS_PER_MCF = 10.37
ELEC_CO2_KG_PER_KWH = 0.3561   # EIA 2024 U.S. grid factor 785 lb/MWh
GAS_CO2_KG_PER_THERM = 5.306   # EPA GHG Emission Factors Hub 2025: 53.06 kg CO2/MMBtu

# Whole-house heat-loss coefficient UA per square foot of floor area, BTU/(h·°F·sq ft).
# Planning-level defaults; the estimated annual heating load can be overridden directly.
UA_FACTORS = {
    "well": 0.20,     # newer, well-insulated and air-sealed home
    "average": 0.28,  # typical existing single-family home
    "poor": 0.40,     # older home with limited insulation / air sealing
}
UA_LABELS = {
    "well": "Well insulated (newer, tight home)",
    "average": "Average (typical existing home)",
    "poor": "Poorly insulated (older, leaky home)",
}

# Default scenario used for the static "at a glance" figures on state pages.
DEFAULT_SCENARIO = {
    "sqft": 2000,
    "insulation": "average",
    "hspf2": 8.5,
    "afue": 80.0,
    "aux_share": 0.0,
    "years": 10,
}


def heating_load_mmbtu(sqft: float, ua_factor: float, hdd: float) -> float:
    """Annual heating load (MMBtu) = floor area × UA factor × HDD × 24 h/day."""
    return sqft * ua_factor * hdd * 24.0 / 1_000_000.0


def hp_electricity_kwh(load_mmbtu: float, hspf2: float, aux_share: float = 0.0) -> float:
    """Electricity used by a heat pump.

    HSPF2 is in Btu of heat per Wh of electricity, so kWh = Btu / (HSPF2 × 1000).
    A share `aux_share` of the load is assumed to be met by resistance backup heat (COP = 1).
    """
    btu = load_mmbtu * 1_000_000.0
    hp_part = (1.0 - aux_share) * btu / (hspf2 * 1000.0)
    aux_part = aux_share * btu / BTU_PER_KWH
    return hp_part + aux_part


def gas_therms(load_mmbtu: float, afue_pct: float) -> float:
    """Natural gas input (therms) = delivered heat / (AFUE/100) / 100,000 Btu per therm."""
    return load_mmbtu * 1_000_000.0 / (afue_pct / 100.0) / BTU_PER_THERM


def load_from_winter_bill(monthly_bill: float, months: float, gas_per_therm: float, afue_pct: float) -> float:
    """Annual heating load (MMBtu) estimated from an average monthly winter gas bill.

    Annual heating gas spend ($) = monthly winter gas bill × heating months
    Gas input (therms)          = spend ÷ gas price ($/therm)
    Delivered heat (MMBtu)      = therms × (AFUE ÷ 100) × 0.1 MMBtu per therm

    Assumes the bill covers heating only. Returns 0 when any input is missing/non-positive.
    """
    if monthly_bill <= 0 or months <= 0 or gas_per_therm <= 0 or afue_pct <= 0:
        return 0.0
    spend = monthly_bill * months
    therms = spend / gas_per_therm
    return therms * (afue_pct / 100.0) * (BTU_PER_THERM / 1_000_000.0)


def compute(
    load_mmbtu: float,
    elec_per_kwh: float,
    gas_per_therm: float,
    hspf2: float,
    afue_pct: float,
    aux_share: float = 0.0,
    installed_cost_diff: float | None = None,
    years: int = 10,
    heat_pump_incentive: float | None = None,
) -> dict:
    """Full comparison for one heating load. Prices are in $/kWh and $/therm.

    installed_cost_diff: extra upfront cost of a heat pump over a gas furnace ($).
    heat_pump_incentive: rebates/tax credits applied to the heat pump upfront cost ($).
      net_upfront_cost = installed_cost_diff − heat_pump_incentive
      simple payback   = max(0, net_upfront_cost) ÷ annual fuel savings (when heat pump saves)
      10-year TCO (HP) = net_upfront_cost + 10 × heat pump annual cost
      10-year TCO (gas)= 10 × gas furnace annual cost (the gas furnace is the baseline)
    """
    load_mmbtu = max(0.0, float(load_mmbtu))
    kwh = hp_electricity_kwh(load_mmbtu, hspf2, aux_share)
    therms = gas_therms(load_mmbtu, afue_pct)

    hp_annual = kwh * elec_per_kwh
    gas_annual = therms * gas_per_therm
    diff = gas_annual - hp_annual            # positive -> heat pump cheaper
    scale = max(hp_annual, gas_annual, 1e-9)
    if abs(diff) / scale < 0.005:
        cheaper = "tie"
    else:
        cheaper = "heat_pump" if diff > 0 else "gas"

    # Break-even points. With 1 unit of load:
    #   kwh_per_btu  = (1-aux)/(HSPF2*1000) + aux/3412
    #   therm_per_btu = 1/(AFUE/100*100000)
    kwh_per_btu = hp_electricity_kwh(1.0, hspf2, aux_share) / 1_000_000.0
    therm_per_btu = gas_therms(1.0, afue_pct) / 1_000_000.0
    breakeven_ratio = therm_per_btu / kwh_per_btu                 # $/kWh ÷ $/therm
    current_ratio = elec_per_kwh / gas_per_therm if gas_per_therm > 0 else float("inf")
    breakeven_elec = gas_per_therm * therm_per_btu / kwh_per_btu  # $/kWh at current gas price
    breakeven_gas = elec_per_kwh * kwh_per_btu / therm_per_btu    # $/therm at current electricity price

    co2_hp = kwh * ELEC_CO2_KG_PER_KWH
    co2_gas = therms * GAS_CO2_KG_PER_THERM

    hp_cost_per_mmbtu = hp_annual / load_mmbtu if load_mmbtu > 0 else 0.0
    gas_cost_per_mmbtu = gas_annual / load_mmbtu if load_mmbtu > 0 else 0.0

    incentive = max(0.0, float(heat_pump_incentive)) if heat_pump_incentive not in (None, "") else 0.0
    payback = None
    net_after_install = None
    net_upfront = None
    tco_hp = tco_gas = tco_diff = None
    tco_winner = None
    if installed_cost_diff is not None and installed_cost_diff >= 0:
        net_upfront = float(installed_cost_diff) - incentive
        if diff > 0:
            payback = max(0.0, net_upfront) / diff
        net_after_install = diff * years - net_upfront
        tco_hp = net_upfront + hp_annual * years
        tco_gas = gas_annual * years
        tco_diff = tco_gas - tco_hp          # positive -> heat pump has lower 10-year TCO
        tco_scale = max(abs(tco_hp), abs(tco_gas), 1e-9)
        if abs(tco_diff) / tco_scale < 0.005:
            tco_winner = "tie"
        else:
            tco_winner = "heat_pump" if tco_diff > 0 else "gas"

    return {
        "load_mmbtu": load_mmbtu,
        "hp_kwh": kwh,
        "gas_therms": therms,
        "hp_annual": hp_annual,
        "gas_annual": gas_annual,
        "annual_diff": diff,
        "cheaper": cheaper,
        "hp_total": hp_annual * years,
        "gas_total": gas_annual * years,
        "savings_total": diff * years,
        "co2_hp_kg": co2_hp,
        "co2_gas_kg": co2_gas,
        "co2_diff_kg": co2_gas - co2_hp,
        "breakeven_ratio": breakeven_ratio,
        "current_ratio": current_ratio,
        "breakeven_elec_at_gas": breakeven_elec,
        "breakeven_gas_at_elec": breakeven_gas,
        "hp_cost_per_mmbtu": hp_cost_per_mmbtu,
        "gas_cost_per_mmbtu": gas_cost_per_mmbtu,
        "cop_seasonal": hspf2 / 3.412,
        "payback_years": payback,
        "net_after_install": net_after_install,
        "heat_pump_incentive": incentive,
        "net_upfront_cost": net_upfront,
        "tco_hp_10": tco_hp,
        "tco_gas_10": tco_gas,
        "tco_diff": tco_diff,
        "tco_winner": tco_winner,
        "years": years,
    }


def compute_for_state(state: dict, scenario: dict | None = None) -> dict:
    """Apply the calculator to a state record from data/state_rates.json."""
    sc = dict(DEFAULT_SCENARIO)
    if scenario:
        sc.update(scenario)
    elec = state["elec_cents_kwh"] / 100.0
    gas = state["gas_usd_therm"]
    load = sc.get("load_mmbtu")
    if load is None:
        load = heating_load_mmbtu(sc["sqft"], UA_FACTORS[sc["insulation"]], state["hdd"])
    out = compute(load, elec, gas, sc["hspf2"], sc["afue"], sc["aux_share"],
                  sc.get("installed_cost_diff"), sc.get("years", 10), sc.get("heat_pump_incentive"))
    out["elec_per_kwh"] = elec
    out["gas_per_therm"] = gas
    out["hdd"] = state["hdd"]
    return out


def load_dataset(path: Path | str = DATA_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    ds = load_dataset()
    for st in ds["states"]:
        if st["postal"] in ("ME", "TX", "CA"):
            r = compute_for_state(st)
            print(st["postal"], {k: (round(v, 2) if isinstance(v, float) else v)
                                 for k, v in r.items() if k in ("load_mmbtu", "hp_kwh", "gas_therms",
                                                                "hp_annual", "gas_annual", "cheaper",
                                                                "breakeven_ratio", "current_ratio")})
