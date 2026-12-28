/*
 * Heat Pump vs Gas Furnace calculator - pure calculation core (no DOM).
 * Mirror of scripts/calc.py. Both must stay in sync; scripts/verify_site.py compares them.
 *
 *  1 kWh   = 3,412 Btu
 *  1 therm = 100,000 Btu
 *  1 Mcf natural gas = 1.037 MMBtu = 10.37 therms (EIA 2025 average 1,037 Btu/cf)
 *  HSPF2 (Btu of heat per Wh) -> seasonal COP = HSPF2 / 3.412
 *  Annual heating load (MMBtu) = floor area (sq ft) x UA factor (Btu/h·°F·sq ft) x HDD x 24 / 1,000,000
 */
(function (root) {
  "use strict";

  var CONST = {
    BTU_PER_KWH: 3412,
    BTU_PER_THERM: 100000,
    THERMS_PER_MCF: 10.37,
    ELEC_CO2_KG_PER_KWH: 0.3561,   // EIA 2024 U.S. grid: 785 lb CO2/MWh
    GAS_CO2_KG_PER_THERM: 5.306    // EPA GHG Emission Factors Hub 2025: 53.06 kg CO2/MMBtu
  };

  var UA_FACTORS = {
    well: 0.20,     // newer, well-insulated and air-sealed home
    average: 0.28,  // typical existing single-family home
    poor: 0.40      // older home with limited insulation / air sealing
  };

  function heatingLoadMmbtu(sqft, uaFactor, hdd) {
    return sqft * uaFactor * hdd * 24 / 1000000;
  }

  function hpElectricityKwh(loadMmbtu, hspf2, auxShare) {
    var btu = loadMmbtu * 1000000;
    var hpPart = (1 - auxShare) * btu / (hspf2 * 1000);
    var auxPart = auxShare * btu / CONST.BTU_PER_KWH;
    return hpPart + auxPart;
  }

  function gasTherms(loadMmbtu, afuePct) {
    return loadMmbtu * 1000000 / (afuePct / 100) / CONST.BTU_PER_THERM;
  }

  // Annual heating load (MMBtu) estimated from an average monthly winter gas bill.
  //   annual heating gas spend = monthlyBill x months
  //   gas input (therms)       = spend / gasPerTherm
  //   delivered heat (MMBtu)   = therms x (afuePct/100) x 0.1 MMBtu per therm
  function loadFromWinterBill(monthlyBill, months, gasPerTherm, afuePct) {
    if (!(monthlyBill > 0) || !(months > 0) || !(gasPerTherm > 0) || !(afuePct > 0)) return 0;
    var spend = monthlyBill * months;
    var therms = spend / gasPerTherm;
    return therms * (afuePct / 100) * (CONST.BTU_PER_THERM / 1000000);
  }

  function compute(inputs) {
    var loadMmbtu = Math.max(0, Number(inputs.loadMmbtu) || 0);
    var elec = Number(inputs.elecPerKwh) || 0;
    var gas = Number(inputs.gasPerTherm) || 0;
    var hspf2 = Number(inputs.hspf2) || 0;
    var afue = Number(inputs.afuePct) || 0;
    var aux = Math.min(1, Math.max(0, Number(inputs.auxShare) || 0));
    var years = Number(inputs.years) || 10;
    var installDiff = inputs.installedCostDiff === null || inputs.installedCostDiff === undefined ||
      inputs.installedCostDiff === "" ? null : Number(inputs.installedCostDiff);
    var incentiveRaw = inputs.heatPumpIncentive;
    var incentive = (incentiveRaw === null || incentiveRaw === undefined || incentiveRaw === "") ? 0 :
      Math.max(0, Number(incentiveRaw) || 0);

    var kwh = hpElectricityKwh(loadMmbtu, hspf2, aux);
    var therms = gasTherms(loadMmbtu, afue);

    var hpAnnual = kwh * elec;
    var gasAnnual = therms * gas;
    var diff = gasAnnual - hpAnnual; // positive -> heat pump cheaper
    var scale = Math.max(hpAnnual, gasAnnual, 1e-9);
    var cheaper = Math.abs(diff) / scale < 0.005 ? "tie" : (diff > 0 ? "heat_pump" : "gas");

    var kwhPerBtu = hpElectricityKwh(1, hspf2, aux) / 1000000;
    var thermPerBtu = gasTherms(1, afue) / 1000000;
    var breakevenRatio = thermPerBtu / kwhPerBtu;
    var currentRatio = gas > 0 ? elec / gas : Infinity;
    var breakevenElec = gas * thermPerBtu / kwhPerBtu;
    var breakevenGas = elec * kwhPerBtu / thermPerBtu;

    var co2Hp = kwh * CONST.ELEC_CO2_KG_PER_KWH;
    var co2Gas = therms * CONST.GAS_CO2_KG_PER_THERM;

    var payback = null;
    var netAfterInstall = null;
    var netUpfront = null;
    var tcoHp = null, tcoGas = null, tcoDiff = null, tcoWinner = null;
    if (installDiff !== null && isFinite(installDiff) && installDiff >= 0) {
      netUpfront = installDiff - incentive;
      if (diff > 0) {
        payback = Math.max(0, netUpfront) / diff;
      }
      netAfterInstall = diff * years - netUpfront;
      tcoHp = netUpfront + hpAnnual * years;
      tcoGas = gasAnnual * years;
      tcoDiff = tcoGas - tcoHp; // positive -> heat pump has lower 10-year TCO
      var tcoScale = Math.max(Math.abs(tcoHp), Math.abs(tcoGas), 1e-9);
      tcoWinner = Math.abs(tcoDiff) / tcoScale < 0.005 ? "tie" : (tcoDiff > 0 ? "heat_pump" : "gas");
    }

    return {
      loadMmbtu: loadMmbtu,
      hpKwh: kwh,
      gasTherms: therms,
      hpAnnual: hpAnnual,
      gasAnnual: gasAnnual,
      annualDiff: diff,
      cheaper: cheaper,
      hpTotal: hpAnnual * years,
      gasTotal: gasAnnual * years,
      savingsTotal: diff * years,
      co2HpKg: co2Hp,
      co2GasKg: co2Gas,
      co2DiffKg: co2Gas - co2Hp,
      breakevenRatio: breakevenRatio,
      currentRatio: currentRatio,
      breakevenElecAtGas: breakevenElec,
      breakevenGasAtElec: breakevenGas,
      hpCostPerMmbtu: loadMmbtu > 0 ? hpAnnual / loadMmbtu : 0,
      gasCostPerMmbtu: loadMmbtu > 0 ? gasAnnual / loadMmbtu : 0,
      copSeasonal: hspf2 / 3.412,
      paybackYears: payback,
      netAfterInstall: netAfterInstall,
      heatPumpIncentive: incentive,
      netUpfrontCost: netUpfront,
      tcoHp10: tcoHp,
      tcoGas10: tcoGas,
      tcoDiff: tcoDiff,
      tcoWinner: tcoWinner,
      years: years
    };
  }

  var api = {
    CONST: CONST,
    UA_FACTORS: UA_FACTORS,
    heatingLoadMmbtu: heatingLoadMmbtu,
    hpElectricityKwh: hpElectricityKwh,
    gasTherms: gasTherms,
    loadFromWinterBill: loadFromWinterBill,
    compute: compute
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.UECCalc = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
