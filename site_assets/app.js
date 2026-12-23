/* Heat Pump vs Gas Furnace Calculator — UI wiring.
 * Depends on calc-core.js (window.UECCalc) and the embedded #uec-state-data JSON. */
(function () {
  "use strict";

  window.__UEC_ERRORS = window.__UEC_ERRORS || [];
  window.addEventListener("error", function (e) {
    window.__UEC_ERRORS.push(String(e.message || e.error || "error"));
  });
  window.addEventListener("unhandledrejection", function (e) {
    window.__UEC_ERRORS.push("unhandledrejection: " + String(e.reason));
  });

  var Calc = window.UECCalc;
  var dataEl = document.getElementById("uec-state-data");
  if (!dataEl || !Calc) { window.__UEC_ERRORS.push("missing data or calc core"); return; }
  var DATA = JSON.parse(dataEl.textContent);
  var STATES = DATA.states;           // [{postal, name, slug, elec_cents_kwh, gas_usd_therm, hdd}, ...]
  var US = DATA.us;                   // {elec_cents_kwh, gas_usd_therm, hdd}
  var root = document.getElementById("calculator");
  var rootPath = (root && root.getAttribute("data-root")) || "";
  var presetPostal = (root && root.getAttribute("data-preset-state")) || "";

  // ---------- element lookup ----------
  function $(id) { return document.getElementById(id); }
  var el = {
    state: $("state"), elec: $("elec-price"), gas: $("gas-price"), rateHint: $("rate-hint"),
    loadModeRadios: document.querySelectorAll('input[name="loadmode"]'),
    estimateFields: $("estimate-fields"), directFields: $("direct-fields"),
    sqft: $("sqft"), insulation: $("insulation"), hdd: $("hdd"), loadDirect: $("load-direct"),
    hpPreset: $("hp-preset"), hspf2: $("hspf2"), afuePreset: $("afue-preset"), afue: $("afue"),
    auxShare: $("aux-share"), installDiff: $("install-diff"),
    resetBtn: $("reset-btn"),
    verdict: $("verdict"), verdictTitle: $("verdict-title"), verdictSub: $("verdict-sub"),
    hpAnnual: $("res-hp-annual"), gasAnnual: $("res-gas-annual"),
    hpMeta: $("res-hp-meta"), gasMeta: $("res-gas-meta"),
    barHp: $("bar-hp"), barGas: $("bar-gas"), barHpVal: $("bar-hp-val"), barGasVal: $("bar-gas-val"),
    barHp10: $("bar-hp-10"), barGas10: $("bar-gas-10"), barHp10Val: $("bar-hp-10-val"), barGas10Val: $("bar-gas-10-val"),
    diffAnnual: $("res-diff-annual"), diff10: $("res-diff-10"),
    beRatio: $("be-ratio"), beCurrent: $("be-current"), beStatus: $("be-status"),
    beElec: $("be-elec"), beGas: $("be-gas"),
    co2Hp: $("co2-hp"), co2Gas: $("co2-gas"), co2Diff: $("co2-diff"),
    loadDisplay: $("load-display"), hpPerMmbtu: $("res-hp-mmbtu"), gasPerMmbtu: $("res-gas-mmbtu"),
    paybackCard: $("payback-card"), paybackYears: $("payback-years"), paybackNet: $("payback-net"), paybackCost: $("payback-cost"),
    assumpList: $("assumptions-list"),
    sourceStrip: $("source-strip")
  };

  // ---------- formatting ----------
  function fmtMoney(v, digits) {
    var d = digits === undefined ? 0 : digits;
    return "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtNum(v, digits) {
    var d = digits === undefined ? 0 : digits;
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function stateByPostal(p) {
    for (var i = 0; i < STATES.length; i++) { if (STATES[i].postal === p) return STATES[i]; }
    return null;
  }

  // ---------- build state select ----------
  function buildStateSelect() {
    if (!el.state) return;
    var html = '<option value="US">U.S. average (EIA prices, mean state HDD)</option>';
    STATES.forEach(function (s) {
      html += '<option value="' + s.postal + '">' + s.name + "</option>";
    });
    el.state.innerHTML = html;
  }

  // ---------- apply a jurisdiction's averages ----------
  function applyJurisdiction(postal) {
    var s = postal === "US" ? US : stateByPostal(postal);
    if (!s) { s = US; postal = "US"; }
    el.state.value = postal;
    el.elec.value = (s.elec_cents_kwh / 100).toFixed(4);
    el.gas.value = Number(s.gas_usd_therm).toFixed(4);
    el.hdd.value = Math.round(s.hdd);
    if (el.rateHint) {
      if (postal === "US") {
        el.rateHint.textContent = "U.S. average residential price from EIA (all states).";
      } else {
        el.rateHint.textContent = s.name + " average: " + s.elec_cents_kwh.toFixed(2) +
          " cents/kWh (EIA) and $" + Number(s.gas_usd_therm).toFixed(3) + "/therm ($" +
          Number(s.gas_usd_mcf).toFixed(2) + "/Mcf). Edit to match your bill.";
      }
    }
  }

  function applyDefaultEfficiencies() {
    el.hpPreset.value = "8.5";
    el.hspf2.value = "8.5";
    el.afuePreset.value = "80";
    el.afue.value = "80";
    el.auxShare.value = "0";
    el.installDiff.value = "";
    el.insulation.value = "average";
    el.sqft.value = "2000";
    setLoadMode("estimate");
  }

  function setLoadMode(mode) {
    el.loadModeRadios.forEach(function (r) { r.checked = (r.value === mode); });
    if (el.estimateFields) el.estimateFields.classList.toggle("hidden", mode !== "estimate");
    if (el.directFields) el.directFields.classList.toggle("hidden", mode !== "direct");
  }
  function getLoadMode() {
    var m = "estimate";
    el.loadModeRadios.forEach(function (r) { if (r.checked) m = r.value; });
    return m;
  }

  // ---------- read inputs ----------
  function getInputs() {
    var mode = getLoadMode();
    var electric = parseFloat(el.elec.value);
    var gasTherm = parseFloat(el.gas.value);
    var hspf2 = parseFloat(el.hspf2.value);
    var afue = parseFloat(el.afue.value);
    var auxPct = parseFloat(el.auxShare.value);
    var aux = isFinite(auxPct) ? Math.min(50, Math.max(0, auxPct)) / 100 : 0;
    var loadMmbtu;
    if (mode === "direct") {
      loadMmbtu = parseFloat(el.loadDirect.value);
      if (!isFinite(loadMmbtu) || loadMmbtu < 0) loadMmbtu = 0;
    } else {
      var sqft = parseFloat(el.sqft.value);
      var hdd = parseFloat(el.hdd.value);
      var ua = Calc.UA_FACTORS[el.insulation.value] || Calc.UA_FACTORS.average;
      if (!isFinite(sqft) || sqft < 0) sqft = 0;
      if (!isFinite(hdd) || hdd < 0) hdd = 0;
      loadMmbtu = Calc.heatingLoadMmbtu(sqft, ua, hdd);
    }
    var diffRaw = el.installDiff.value.trim();
    var installDiff = diffRaw === "" ? null : parseFloat(diffRaw);
    if (installDiff !== null && (!isFinite(installDiff) || installDiff < 0)) installDiff = null;

    return {
      mode: mode,
      postal: el.state.value,
      elecPerKwh: isFinite(electric) ? electric : 0,
      gasPerTherm: isFinite(gasTherm) ? gasTherm : 0,
      hspf2: isFinite(hspf2) && hspf2 > 0 ? hspf2 : 0,
      afuePct: isFinite(afue) && afue > 0 ? afue : 0,
      auxShare: aux,
      loadMmbtu: loadMmbtu,
      installedCostDiff: installDiff,
      years: 10,
      sqft: parseFloat(el.sqft.value) || 0,
      hdd: parseFloat(el.hdd.value) || 0,
      insulation: el.insulation.value
    };
  }

  // ---------- render ----------
  function render() {
    var inp = getInputs();
    var r = Calc.compute(inp);

    // Load display
    el.loadDisplay.textContent = fmtNum(r.loadMmbtu, 1) + " MMBtu / yr" +
      (inp.mode === "estimate" ? " (estimated from home size and climate)" : " (entered directly)");

    // Stat cards
    el.hpAnnual.textContent = fmtMoney(r.hpAnnual);
    el.gasAnnual.textContent = fmtMoney(r.gasAnnual);
    el.hpMeta.textContent = fmtNum(r.hpKwh, 0) + " kWh × " + fmtMoney(inp.elecPerKwh, 3) + "/kWh";
    el.gasMeta.textContent = fmtNum(r.gasTherms, 0) + " therms × " + fmtMoney(inp.gasPerTherm, 2) + "/therm";
    el.hpPerMmbtu.textContent = fmtMoney(r.hpCostPerMmbtu, 2) + " / MMBtu";
    el.gasPerMmbtu.textContent = fmtMoney(r.gasCostPerMmbtu, 2) + " / MMBtu";

    // Verdict
    var cls, title, sub;
    var absDiff = Math.abs(r.annualDiff);
    if (r.cheaper === "heat_pump") {
      cls = "good-hp";
      title = "Heat pump: about " + fmtMoney(absDiff) + " less per year";
      sub = "Heating with a heat pump costs " + fmtMoney(r.hpAnnual) + "/yr vs " + fmtMoney(r.gasAnnual) +
        "/yr for a gas furnace at these rates — " + fmtMoney(r.savingsTotal) + " over 10 years.";
    } else if (r.cheaper === "gas") {
      cls = "good-gas";
      title = "Gas furnace: about " + fmtMoney(absDiff) + " less per year";
      sub = "Heating with a gas furnace costs " + fmtMoney(r.gasAnnual) + "/yr vs " + fmtMoney(r.hpAnnual) +
        "/yr for a heat pump at these rates — " + fmtMoney(Math.abs(r.savingsTotal)) + " over 10 years.";
    } else {
      cls = "neutral";
      title = "About the same annual heating cost";
      sub = "The two options cost within 0.5% of each other at these rates (" + fmtMoney(r.hpAnnual) +
        " vs " + fmtMoney(r.gasAnnual) + " per year).";
    }
    el.verdict.className = "verdict " + cls;
    el.verdictTitle.textContent = title;
    el.verdictSub.textContent = sub;

    // Bars (annual)
    var maxAnnual = Math.max(r.hpAnnual, r.gasAnnual, 1);
    el.barHp.style.width = (100 * r.hpAnnual / maxAnnual).toFixed(1) + "%";
    el.barGas.style.width = (100 * r.gasAnnual / maxAnnual).toFixed(1) + "%";
    el.barHpVal.textContent = fmtMoney(r.hpAnnual);
    el.barGasVal.textContent = fmtMoney(r.gasAnnual);
    // Bars (10-year)
    var max10 = Math.max(r.hpTotal, r.gasTotal, 1);
    el.barHp10.style.width = (100 * r.hpTotal / max10).toFixed(1) + "%";
    el.barGas10.style.width = (100 * r.gasTotal / max10).toFixed(1) + "%";
    el.barHp10Val.textContent = fmtMoney(r.hpTotal);
    el.barGas10Val.textContent = fmtMoney(r.gasTotal);

    // Difference row
    var diffSign = r.annualDiff >= 0 ? "Heat pump saves " : "Gas furnace saves ";
    el.diffAnnual.textContent = diffSign + fmtMoney(absDiff) + " / yr";
    el.diff10.textContent = diffSign + fmtMoney(Math.abs(r.savingsTotal)) + " over " + r.years + " years";

    // Break-even
    el.beRatio.textContent = fmtNum(r.breakevenRatio, 3);
    el.beCurrent.textContent = isFinite(r.currentRatio) ? fmtNum(r.currentRatio, 3) : "—";
    var hpCheaperNow = r.currentRatio < r.breakevenRatio;
    el.beStatus.textContent = hpCheaperNow ? "Below break-even — heat pump wins" : "Above break-even — gas furnace wins";
    el.beStatus.className = "badge " + (hpCheaperNow ? "hp" : "gas");
    el.beElec.textContent = fmtMoney(r.breakevenElecAtGas, 3) + " / kWh";
    el.beGas.textContent = fmtMoney(r.breakevenGasAtElec, 2) + " / therm";

    // CO2
    el.co2Hp.textContent = fmtNum(r.co2HpKg, 0) + " kg CO₂ / yr";
    el.co2Gas.textContent = fmtNum(r.co2GasKg, 0) + " kg CO₂ / yr";
    var co2Abs = Math.abs(r.co2DiffKg);
    var co2Base = Math.max(r.co2HpKg, r.co2GasKg, 1e-9);
    if (Math.abs(r.co2DiffKg) / co2Base < 0.005) {
      el.co2Diff.textContent = "About the same";
    } else if (r.co2DiffKg > 0) {
      el.co2Diff.textContent = "Heat pump emits " + fmtNum(co2Abs, 0) + " kg less (" + fmtNum(100 * co2Abs / co2Base, 0) + "% lower)";
    } else {
      el.co2Diff.textContent = "Heat pump emits " + fmtNum(co2Abs, 0) + " kg more (" + fmtNum(100 * co2Abs / co2Base, 0) + "% higher)";
    }

    // Payback (optional)
    if (r.paybackYears !== null) {
      el.paybackCard.classList.remove("hidden");
      el.paybackCost.textContent = fmtMoney(inp.installedCostDiff);
      el.paybackYears.textContent = fmtNum(r.paybackYears, 1) + " years";
      el.paybackNet.textContent = (r.netAfterInstall >= 0 ? "+" : "−") + fmtMoney(Math.abs(r.netAfterInstall)) +
        " over " + r.years + " years";
    } else {
      el.paybackCard.classList.add("hidden");
    }

    // Assumptions list
    var sName = inp.postal === "US" ? "the U.S. average" : (stateByPostal(inp.postal) || {}).name;
    var insLabel = el.insulation.options[el.insulation.selectedIndex] ? el.insulation.options[el.insulation.selectedIndex].text : inp.insulation;
    var items = [
      "Electricity: " + fmtMoney(inp.elecPerKwh, 3) + "/kWh · Natural gas: " + fmtMoney(inp.gasPerTherm, 3) +
        "/therm" + (sName ? " (" + sName + " averages, editable above)" : ""),
      "Annual heating load: " + fmtNum(r.loadMmbtu, 1) + " MMBtu" +
        (inp.mode === "estimate" ? " = " + fmtNum(inp.sqft, 0) + " sq ft × " + fmtNum(Calc.UA_FACTORS[inp.insulation] || 0, 2) +
          " Btu/(h·°F·sq ft) × " + fmtNum(inp.hdd, 0) + " HDD × 24 h" : " (entered directly)") +
        (inp.mode === "estimate" ? " — " + insLabel : ""),
      "Heat pump: HSPF2 " + fmtNum(inp.hspf2, 1) + " → seasonal COP " + fmtNum(r.copSeasonal, 2) +
        "; backup resistance heat supplies " + fmtNum(inp.auxShare * 100, 0) + "% of the load",
      "Gas furnace: " + fmtNum(inp.afuePct, 0) + "% AFUE",
      "10-year totals are simple sums with constant prices (no inflation, discounting or maintenance)."
    ];
    el.assumpList.innerHTML = items.map(function (t) { return "<li>" + t + "</li>"; }).join("");
  }

  // ---------- events ----------
  el.state.addEventListener("change", function () {
    applyJurisdiction(el.state.value);
    render();
  });
  [el.elec, el.gas, el.hdd, el.sqft, el.loadDirect, el.auxShare, el.installDiff].forEach(function (node) {
    if (node) node.addEventListener("input", render);
  });
  el.insulation.addEventListener("change", render);

  el.hpPreset.addEventListener("change", function () {
    if (el.hpPreset.value !== "custom") { el.hspf2.value = el.hpPreset.value; render(); }
  });
  el.afuePreset.addEventListener("change", function () {
    if (el.afuePreset.value !== "custom") { el.afue.value = el.afuePreset.value; render(); }
  });
  el.hspf2.addEventListener("input", function () {
    var match = false;
    for (var i = 0; i < el.hpPreset.options.length; i++) {
      if (el.hpPreset.options[i].value === el.hspf2.value) { el.hpPreset.value = el.hspf2.value; match = true; }
    }
    if (!match) el.hpPreset.value = "custom";
    render();
  });
  el.afue.addEventListener("input", function () {
    var match = false;
    for (var i = 0; i < el.afuePreset.options.length; i++) {
      if (el.afuePreset.options[i].value === el.afue.value) { el.afuePreset.value = el.afue.value; match = true; }
    }
    if (!match) el.afuePreset.value = "custom";
    render();
  });
  el.loadModeRadios.forEach(function (r) {
    r.addEventListener("change", function () { setLoadMode(getLoadMode()); render(); });
  });
  el.resetBtn.addEventListener("click", function () {
    applyDefaultEfficiencies();
    applyJurisdiction(el.state.value);
    render();
  });

  // ---------- boot ----------
  buildStateSelect();
  applyDefaultEfficiencies();
  var initial = presetPostal;
  if (!initial) {
    try {
      var qp = new URLSearchParams(window.location.search).get("state");
      if (qp && (qp.toUpperCase() === "US" || stateByPostal(qp.toUpperCase()))) initial = qp.toUpperCase();
    } catch (err) { /* URLSearchParams unsupported: ignore */ }
  }
  applyJurisdiction(initial || "US");
  render();

  window.UEC_APP = { getInputs: getInputs, render: render, getState: function () { return Calc.compute(getInputs()); } };
  window.__UEC_READY = true;
})();
