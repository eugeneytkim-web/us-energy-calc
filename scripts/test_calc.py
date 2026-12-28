#!/usr/bin/env python3
"""
Unit tests for the calculation engine and the state dataset.

Run:  python3 scripts/test_calc.py        (or: python3 -m unittest discover -s scripts -p "test_*.py")
Standard library only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calc  # noqa: E402

DS = calc.load_dataset()
STATES = {s["postal"]: s for s in DS["states"]}


def usd(v: float) -> float:
    return round(v, 2)


class TestFormulas(unittest.TestCase):
    def test_heating_load_degree_day_formula(self):
        # 2,000 sq ft, average UA 0.28, 5,000 HDD -> 2000*0.28*5000*24/1e6 = 67.2 MMBtu
        self.assertAlmostEqual(calc.heating_load_mmbtu(2000, 0.28, 5000), 67.2, places=6)
        # Doubling floor area or HDD doubles the load
        self.assertAlmostEqual(calc.heating_load_mmbtu(4000, 0.28, 5000),
                               2 * calc.heating_load_mmbtu(2000, 0.28, 5000))
        self.assertAlmostEqual(calc.heating_load_mmbtu(2000, 0.28, 10000),
                               2 * calc.heating_load_mmbtu(2000, 0.28, 5000))
        # Better insulation lowers the load
        self.assertLess(calc.heating_load_mmbtu(2000, 0.20, 5000), calc.heating_load_mmbtu(2000, 0.28, 5000))
        self.assertGreater(calc.heating_load_mmbtu(2000, 0.40, 5000), calc.heating_load_mmbtu(2000, 0.28, 5000))

    def test_hp_electricity(self):
        # 100 MMBtu at HSPF2 8.5 -> 100e6 / 8500 = 11,764.7 kWh
        self.assertAlmostEqual(calc.hp_electricity_kwh(100, 8.5, 0), 100e6 / 8500, places=4)
        # Higher HSPF2 uses less electricity
        self.assertLess(calc.hp_electricity_kwh(100, 9.5, 0), calc.hp_electricity_kwh(100, 8.5, 0))
        # 10% resistance backup: 0.9*HP + 0.1*(Btu/3412)
        expected = 0.9 * 100e6 / 8500 + 0.1 * 100e6 / 3412
        self.assertAlmostEqual(calc.hp_electricity_kwh(100, 8.5, 0.10), expected, places=4)
        # Sanity: seasonal COP = HSPF2/3.412 -> ~2.5 for HSPF2 8.5
        self.assertAlmostEqual(8.5 / 3.412, 2.4912, places=3)

    def test_gas_therms(self):
        # 100 MMBtu delivered at 80% AFUE -> 125 MMBtu input -> 1,250 therms
        self.assertAlmostEqual(calc.gas_therms(100, 80), 1250.0, places=6)
        # At 95% AFUE -> 1,052.6 therms
        self.assertAlmostEqual(calc.gas_therms(100, 95), 100e6 / 0.95 / 100000, places=6)
        self.assertLess(calc.gas_therms(100, 95), calc.gas_therms(100, 80))

    def test_breakeven_ratio_equals_hspf2_over_afue(self):
        for hspf2, afue in [(8.5, 80), (9.5, 95), (7.5, 80), (10.0, 90)]:
            r = calc.compute(60, 0.15, 1.50, hspf2, afue, 0.0)
            self.assertAlmostEqual(r["breakeven_ratio"], hspf2 / afue, places=9)

    def test_at_breakeven_prices_costs_are_equal(self):
        for hspf2, afue, aux in [(8.5, 80, 0.0), (9.5, 95, 0.0), (8.5, 80, 0.10), (7.5, 95, 0.05)]:
            probe = calc.compute(60, 0.15, 1.50, hspf2, afue, aux)
            r = calc.compute(60, probe["breakeven_elec_at_gas"], 1.50, hspf2, afue, aux)
            self.assertAlmostEqual(r["hp_annual"], r["gas_annual"], places=6)
            self.assertEqual(r["cheaper"], "tie")
            # And the gas break-even price at the current electric rate mirrors it
            r2 = calc.compute(60, 0.15, probe["breakeven_gas_at_elec"], hspf2, afue, aux)
            self.assertAlmostEqual(r2["hp_annual"], r2["gas_annual"], places=6)

    def test_breakeven_direction(self):
        # Price slightly below break-even -> heat pump cheaper; slightly above -> gas cheaper
        base = calc.compute(60, 0.15, 1.50, 8.5, 80, 0.0)
        be = base["breakeven_elec_at_gas"]
        below = calc.compute(60, be * 0.98, 1.50, 8.5, 80, 0.0)
        above = calc.compute(60, be * 1.02, 1.50, 8.5, 80, 0.0)
        self.assertEqual(below["cheaper"], "heat_pump")
        self.assertGreater(below["annual_diff"], 0)
        self.assertEqual(above["cheaper"], "gas")
        self.assertLess(above["annual_diff"], 0)

    def test_backup_heat_makes_heat_pump_more_expensive(self):
        clean = calc.compute(80, 0.16, 1.50, 8.5, 80, 0.0)
        aux = calc.compute(80, 0.16, 1.50, 8.5, 80, 0.15)
        self.assertGreater(aux["hp_annual"], clean["hp_annual"])
        self.assertEqual(aux["gas_annual"], clean["gas_annual"])
        # Backup heat lowers the break-even ratio (heat pump must be cheaper to still win)
        self.assertLess(aux["breakeven_ratio"], clean["breakeven_ratio"])

    def test_ten_year_totals_and_co2(self):
        r = calc.compute(60, 0.15, 1.50, 8.5, 80, 0.0)
        self.assertAlmostEqual(r["hp_total"], r["hp_annual"] * 10, places=9)
        self.assertAlmostEqual(r["gas_total"], r["gas_annual"] * 10, places=9)
        self.assertAlmostEqual(r["savings_total"], r["annual_diff"] * 10, places=9)
        self.assertAlmostEqual(r["co2_hp_kg"], r["hp_kwh"] * 0.3561, places=6)
        self.assertAlmostEqual(r["co2_gas_kg"], r["gas_therms"] * 5.306, places=6)
        self.assertGreater(r["co2_hp_kg"], 0)
        self.assertGreater(r["co2_gas_kg"], 0)
        # Physically: 60 MMBtu from gas at 80% AFUE = 750 therms -> ~3,980 kg CO2
        self.assertAlmostEqual(r["co2_gas_kg"], 750 * 5.306, delta=1)

    def test_payback(self):
        # Annual savings ~$400 -> $4,000 premium pays back in ~10 years
        r = calc.compute(100, 0.10, 2.00, 9.0, 80, 0.0, installed_cost_diff=4000)
        self.assertIsNotNone(r["payback_years"])
        self.assertAlmostEqual(r["payback_years"], 4000 / r["annual_diff"], places=9)
        self.assertAlmostEqual(r["net_after_install"], r["annual_diff"] * 10 - 4000, places=6)
        # No savings -> no payback
        r2 = calc.compute(100, 0.30, 1.00, 8.5, 95, 0.0, installed_cost_diff=4000)
        self.assertEqual(r2["cheaper"], "gas")
        self.assertIsNone(r2["payback_years"])

    def test_zero_load(self):
        r = calc.compute(0, 0.2, 1.5, 8.5, 80)
        self.assertEqual(r["hp_annual"], 0)
        self.assertEqual(r["gas_annual"], 0)
        self.assertEqual(r["cheaper"], "tie")

    def test_load_from_winter_bill(self):
        # $150/mo x 6 months = $900; at $1.50/therm -> 600 therms; 80% AFUE -> 480 therms delivered = 48 MMBtu
        self.assertAlmostEqual(calc.load_from_winter_bill(150, 6, 1.50, 80), 48.0, places=9)
        # Formula components: spend / price * (AFUE/100) * 0.1
        self.assertAlmostEqual(calc.load_from_winter_bill(200, 5, 2.00, 95), 200 * 5 / 2.00 * 0.95 * 0.1, places=9)
        # Proportional to bill and months; higher furnace efficiency means more delivered heat from the same gas
        self.assertAlmostEqual(calc.load_from_winter_bill(300, 6, 1.50, 80),
                               2 * calc.load_from_winter_bill(150, 6, 1.50, 80), places=9)
        self.assertAlmostEqual(calc.load_from_winter_bill(150, 12, 1.50, 80),
                               2 * calc.load_from_winter_bill(150, 6, 1.50, 80), places=9)
        self.assertGreater(calc.load_from_winter_bill(150, 6, 1.50, 95),
                           calc.load_from_winter_bill(150, 6, 1.50, 80))
        # Missing/invalid inputs give zero load
        self.assertEqual(calc.load_from_winter_bill(0, 6, 1.50, 80), 0.0)
        self.assertEqual(calc.load_from_winter_bill(150, 0, 1.50, 80), 0.0)
        self.assertEqual(calc.load_from_winter_bill(150, 6, 0, 80), 0.0)
        self.assertEqual(calc.load_from_winter_bill(150, 6, 1.50, 0), 0.0)
        # End-to-end: bill mode load fed into compute gives the same annual costs as entering that load directly
        load = calc.load_from_winter_bill(150, 6, 1.50, 80)
        r_bill = calc.compute(load, 0.16, 1.50, 8.5, 80)
        r_direct = calc.compute(48.0, 0.16, 1.50, 8.5, 80)
        self.assertAlmostEqual(r_bill["hp_annual"], r_direct["hp_annual"], places=9)
        self.assertAlmostEqual(r_bill["gas_annual"], r_direct["gas_annual"], places=9)

    def test_total_cost_of_ownership_and_incentives(self):
        base = calc.compute(100, 0.10, 2.00, 9.0, 80, 0.0)
        self.assertGreater(base["annual_diff"], 0)  # heat pump cheaper to run
        self.assertIsNone(base["net_upfront_cost"])
        self.assertIsNone(base["tco_hp_10"])

        # $4,000 extra upfront and $1,500 incentive -> $2,500 net upfront
        r = calc.compute(100, 0.10, 2.00, 9.0, 80, 0.0, installed_cost_diff=4000, heat_pump_incentive=1500)
        self.assertAlmostEqual(r["net_upfront_cost"], 2500.0, places=9)
        self.assertAlmostEqual(r["payback_years"], 2500.0 / r["annual_diff"], places=9)
        self.assertAlmostEqual(r["tco_hp_10"], 2500.0 + r["hp_total"], places=9)
        self.assertAlmostEqual(r["tco_gas_10"], r["gas_total"], places=9)
        self.assertAlmostEqual(r["tco_diff"], r["tco_gas_10"] - r["tco_hp_10"], places=9)
        self.assertAlmostEqual(r["net_after_install"], r["tco_diff"], places=9)
        # Gas furnace has zero upfront cost as the baseline
        self.assertAlmostEqual(r["tco_gas_10"], r["gas_annual"] * 10, places=9)

        # Incentives larger than the cost premium -> negative net upfront cost, immediate payback, lower TCO
        r2 = calc.compute(100, 0.10, 2.00, 9.0, 80, 0.0, installed_cost_diff=1000, heat_pump_incentive=2500)
        self.assertAlmostEqual(r2["net_upfront_cost"], -1500.0, places=9)
        self.assertEqual(r2["payback_years"], 0.0)
        self.assertAlmostEqual(r2["tco_hp_10"], -1500.0 + r2["hp_total"], places=9)

        # When the heat pump costs more to run, there is no payback but 10-year TCO is still computed
        r3 = calc.compute(100, 0.30, 1.00, 8.5, 95, 0.0, installed_cost_diff=4000, heat_pump_incentive=1000)
        self.assertEqual(r3["cheaper"], "gas")
        self.assertIsNone(r3["payback_years"])
        self.assertAlmostEqual(r3["tco_hp_10"], 3000.0 + r3["hp_total"], places=9)
        self.assertAlmostEqual(r3["tco_gas_10"], r3["gas_total"], places=9)
        self.assertEqual(r3["tco_winner"], "gas")

        # TCO winner flips with a large incentive
        r4 = calc.compute(100, 0.10, 2.00, 9.0, 80, 0.0, installed_cost_diff=4000, heat_pump_incentive=0)
        self.assertEqual(r4["tco_winner"], "gas" if r4["tco_diff"] < 0 else "heat_pump")

    def test_compute_for_state_passes_incentive(self):
        st = STATES["TX"]
        r = calc.compute_for_state(st, {"installed_cost_diff": 5000, "heat_pump_incentive": 2000})
        self.assertAlmostEqual(r["net_upfront_cost"], 3000.0, places=9)
        self.assertAlmostEqual(r["tco_hp_10"], 3000.0 + r["hp_total"], places=9)
        self.assertAlmostEqual(r["tco_gas_10"], r["gas_total"], places=9)


class TestRealStateExtremes(unittest.TestCase):
    """Sanity checks with real EIA/NOAA data: do results behave physically?"""

    def test_electricity_and_gas_use_the_same_annual_period(self):
        src = DS["meta"]["sources"]
        elec_p = str(src["electricity"]["period"])
        gas_p = str(src["natural_gas"]["period"])
        self.assertEqual(elec_p, gas_p, "electricity and gas must cover the same year")
        self.assertRegex(elec_p, r"^\d{4}$", "prices should be calendar-year annual averages")
        self.assertEqual(str(src["electricity"]["prev_period"]), str(int(elec_p) - 1))
        self.assertEqual(str(src["natural_gas"]["prev_period"]), str(int(gas_p) - 1))
        self.assertIn("annual", DS["meta"]["period_alignment"].lower())
        for s in DS["states"]:
            self.assertIsNotNone(s["elec_prev_cents_kwh"], s["postal"])
            self.assertIsNotNone(s.get("gas_prev_usd_mcf"), s["postal"])

    def scenario(self, postal, **kw):
        st = STATES[postal]
        return st, calc.compute_for_state(st, kw or None)

    def test_cold_vs_mild_load(self):
        _, me = self.scenario("ME")
        _, fl = self.scenario("FL")
        self.assertGreater(me["load_mmbtu"], 10 * fl["load_mmbtu"])  # 7758 vs 646 HDD
        self.assertGreater(me["gas_annual"], fl["gas_annual"])
        self.assertGreater(me["hp_annual"], fl["hp_annual"])

    def test_high_vs_low_electricity_price(self):
        # Same load and equipment, only the price differs
        load = 60.0
        cheap = calc.compute(load, 0.10, 1.50, 8.5, 80)
        pricey = calc.compute(load, 0.35, 1.50, 8.5, 80)
        self.assertAlmostEqual(pricey["hp_annual"] / cheap["hp_annual"], 3.5, places=6)
        self.assertEqual(cheap["gas_annual"], pricey["gas_annual"])
        self.assertEqual(cheap["cheaper"], "heat_pump")
        self.assertEqual(pricey["cheaper"], "gas")

    def test_state_ratio_matches_cheaper_flag(self):
        for s in DS["states"]:
            r = calc.compute_for_state(s)
            ratio = (s["elec_cents_kwh"] / 100.0) / s["gas_usd_therm"]
            self.assertAlmostEqual(r["current_ratio"], ratio, places=9)
            self.assertAlmostEqual(r["breakeven_ratio"], 8.5 / 80.0, places=9)
            if abs(ratio / r["breakeven_ratio"] - 1) > 0.01:
                expected = "heat_pump" if ratio < r["breakeven_ratio"] else "gas"
                self.assertEqual(r["cheaper"], expected, msg=f"{s['postal']} ratio={ratio:.4f}")
            # Costs must be positive and proportional to load
            self.assertGreater(r["hp_annual"], 0)
            self.assertGreater(r["gas_annual"], 0)
            self.assertAlmostEqual(r["hp_cost_per_mmbtu"], r["hp_annual"] / r["load_mmbtu"], places=9)

    def test_expected_winners_in_extremes(self):
        # Very cheap electricity relative to gas -> heat pump wins
        _, wa = self.scenario("WA")   # 15.04 c/kWh, $1.624/therm -> ratio 0.093
        self.assertEqual(wa["cheaper"], "heat_pump")
        # Expensive electricity, cheap gas -> gas wins
        _, me = self.scenario("ME")   # 30.44 c/kWh, $1.862/therm -> ratio 0.164
        self.assertEqual(me["cheaper"], "gas")
        _, ca = self.scenario("CA")   # 32.78 c/kWh, $2.032/therm -> ratio 0.161
        self.assertEqual(ca["cheaper"], "gas")

    def test_afue_80_vs_95_and_hspf2_cold_climate_vs_standard(self):
        _, me80 = self.scenario("ME", afue=80.0)
        _, me95 = self.scenario("ME", afue=95.0)
        self.assertAlmostEqual(me95["gas_therms"], me80["gas_therms"] * 80 / 95, delta=1)
        self.assertLess(me95["gas_annual"], me80["gas_annual"])
        self.assertAlmostEqual(me95["breakeven_ratio"], 8.5 / 95, places=9)

        _, hp85 = self.scenario("ME", hspf2=8.5)
        _, hp95 = self.scenario("ME", hspf2=9.5)
        self.assertAlmostEqual(hp95["hp_kwh"], hp85["hp_kwh"] * 8.5 / 9.5, delta=1)
        self.assertLess(hp95["hp_annual"], hp85["hp_annual"])

    def test_all_states_have_plausible_values(self):
        self.assertEqual(len(DS["states"]), 51)
        self.assertEqual(len({s["postal"] for s in DS["states"]}), 51)
        for s in DS["states"]:
            self.assertTrue(5 <= s["elec_cents_kwh"] <= 90, s["postal"])
            self.assertTrue(3 <= s["gas_usd_mcf"] <= 90, s["postal"])
            self.assertAlmostEqual(s["gas_usd_therm"], round(s["gas_usd_mcf"] / 10.37, 4), places=4)
            self.assertTrue(0 <= s["hdd"] <= 12000, s["postal"])
            for nb in s["neighbors"]:
                self.assertIn(nb, STATES, msg=f"{s['postal']} neighbor {nb}")
        # US totals present
        self.assertGreater(DS["us_summary"]["elec_cents_kwh"], 0)
        self.assertGreater(DS["us_summary"]["gas_usd_therm"], 0)
        # Hawaii has negligible heating degree days (1 HDD normal at Lihue); Alaska is the coldest
        self.assertEqual(STATES["HI"]["hdd"], 1)
        self.assertEqual(max(DS["states"], key=lambda x: x["hdd"])["postal"], "AK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
