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
  if (!dataEl) { return; }  // pages without the calculator (methodology, about, privacy, 404)
  if (!Calc) { window.__UEC_ERRORS.push("missing calc core"); return; }
  var DATA = JSON.parse(dataEl.textContent);
  var STATES = DATA.states;           // [{postal, name, slug, elec_cents_kwh, gas_usd_therm, hdd}, ...]
  var US = DATA.us;                   // {elec_cents_kwh, gas_usd_therm, hdd}
  var PERIOD = DATA.period || "2025";
  var root = document.getElementById("calculator");
  var rootPath = (root && root.getAttribute("data-root")) || "";
  var presetPostal = (root && root.getAttribute("data-preset-state")) || "";

  // ---------- element lookup ----------
  function $(id) { return document.getElementById(id); }
  var el = {
    state: $("state"), elec: $("elec-price"), gas: $("gas-price"), rateHint: $("rate-hint"),
    loadModeRadios: document.querySelectorAll('input[name="loadmode"]'),
    estimateFields: $("estimate-fields"), billFields: $("bill-fields"), directFields: $("direct-fields"),
    sqft: $("sqft"), insulation: $("insulation"), hdd: $("hdd"),
    winterBill: $("winter-bill"), billMonths: $("bill-months"), loadDirect: $("load-direct"),
    hpPreset: $("hp-preset"), hspf2: $("hspf2"), afuePreset: $("afue-preset"), afue: $("afue"),
    auxShare: $("aux-share"), installDiff: $("install-diff"), hpIncentive: $("hp-incentive"),
    resetBtn: $("reset-btn"), copyBtn: $("copy-summary-btn"), copyStatus: $("copy-status"),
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
    tcoUpfront: $("tco-upfront"), tcoIncentive: $("tco-incentive"), tcoNet: $("tco-net"),
    tcoHp: $("tco-hp"), tcoGas: $("tco-gas"), tcoDiff: $("tco-diff"), tcoPayback: $("tco-payback"),
    assumpList: $("assumptions-list"),
    sourceStrip: $("source-strip"),
    resultsBody: $("results-body"), resultsEmpty: $("results-empty"),
    resultsEmptyTitle: $("results-empty-title"), resultsEmptySub: $("results-empty-sub")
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
        el.rateHint.textContent = "U.S. average residential prices from EIA (" + PERIOD + " annual averages for both fuels).";
      } else {
        el.rateHint.textContent = s.name + " average (" + PERIOD + " annual, EIA): " + s.elec_cents_kwh.toFixed(2) +
          " cents/kWh and $" + Number(s.gas_usd_therm).toFixed(3) + "/therm ($" +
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
    el.hpIncentive.value = "";
    el.winterBill.value = "";
    el.billMonths.value = "6";
    el.insulation.value = "average";
    el.sqft.value = "2000";
    el.loadDirect.value = "60";
    setLoadMode("estimate");
  }

  function setLoadMode(mode) {
    el.loadModeRadios.forEach(function (r) { r.checked = (r.value === mode); });
    if (el.estimateFields) el.estimateFields.classList.toggle("hidden", mode !== "estimate");
    if (el.billFields) el.billFields.classList.toggle("hidden", mode !== "bill");
    if (el.directFields) el.directFields.classList.toggle("hidden", mode !== "direct");
  }
  function getLoadMode() {
    var m = "estimate";
    el.loadModeRadios.forEach(function (r) { if (r.checked) m = r.value; });
    return m;
  }

  // ---------- preset sync ----------
  function syncHpPreset() {
    var match = false;
    for (var i = 0; i < el.hpPreset.options.length; i++) {
      if (el.hpPreset.options[i].value === el.hspf2.value) { el.hpPreset.value = el.hspf2.value; match = true; }
    }
    if (!match) el.hpPreset.value = "custom";
  }
  function syncAfuePreset() {
    var match = false;
    for (var i = 0; i < el.afuePreset.options.length; i++) {
      if (el.afuePreset.options[i].value === el.afue.value) { el.afuePreset.value = el.afue.value; match = true; }
    }
    if (!match) el.afuePreset.value = "custom";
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
    var bill = parseFloat(el.winterBill.value);
    var months = parseFloat(el.billMonths.value);
    if (!isFinite(bill) || bill < 0) bill = 0;
    if (!isFinite(months) || months < 0) months = 0;
    var loadMmbtu;
    if (mode === "direct") {
      loadMmbtu = parseFloat(el.loadDirect.value);
      if (!isFinite(loadMmbtu) || loadMmbtu < 0) loadMmbtu = 0;
    } else if (mode === "bill") {
      loadMmbtu = Calc.loadFromWinterBill(bill, months,
        isFinite(gasTherm) ? gasTherm : 0, isFinite(afue) ? afue : 0);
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
    var incRaw = el.hpIncentive.value.trim();
    var incentive = incRaw === "" ? 0 : parseFloat(incRaw);
    if (!isFinite(incentive) || incentive < 0) incentive = 0;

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
      heatPumpIncentive: incentive,
      years: 10,
      sqft: parseFloat(el.sqft.value) || 0,
      hdd: parseFloat(el.hdd.value) || 0,
      insulation: el.insulation.value,
      bill: bill,
      months: months
    };
  }

  // ---------- empty / invalid input state ----------
  // When the selected load mode has no usable value (for example Winter gas bill mode with the
  // bill field left empty or set to 0), every result card is hidden and a clear prompt is
  // shown instead of meaningless $0 / 0 kg / 0 MMBtu output.
  function getEmptyState(inp, r) {
    var emptySub = "Results appear here as soon as a valid value is entered.";
    if (inp.mode === "bill") {
      if (!(inp.bill > 0)) {
        return {
          title: "Enter your average monthly winter gas bill above to calculate your home's heating cost.",
          sub: "Use the heating portion of one winter month's gas bill. Results appear as soon as you enter an amount."
        };
      }
      if (!(inp.months > 0)) {
        return {
          title: "Enter how many heating months your winter gas bill covers to calculate your home's heating cost.",
          sub: "Use 1–12 months. Results appear as soon as you enter a valid number."
        };
      }
    } else if (inp.mode === "direct") {
      if (!(inp.loadMmbtu > 0)) {
        return {
          title: "Enter your annual heating load above to calculate your home's heating cost.",
          sub: "Enter the annual heating load in MMBtu (10 therms = 293 kWh)."
        };
      }
    } else {
      if (!(inp.sqft > 0)) {
        return {
          title: "Enter your heated floor area above to calculate your home's heating cost.",
          sub: "Home size and heating degree days set the estimated annual heating load."
        };
      }
      if (!(inp.hdd > 0)) {
        return {
          title: "Enter your heating degree days above to calculate your home's heating cost.",
          sub: "Home size and heating degree days set the estimated annual heating load."
        };
      }
    }
    if (!(inp.elecPerKwh > 0)) {
      return { title: "Enter your electricity price ($/kWh) above to calculate your home's heating cost.", sub: emptySub };
    }
    if (!(inp.gasPerTherm > 0)) {
      return { title: "Enter your natural gas price ($/therm) above to calculate your home's heating cost.", sub: emptySub };
    }
    if (!(inp.hspf2 > 0)) {
      return { title: "Enter your heat pump HSPF2 rating above to calculate your home's heating cost.", sub: emptySub };
    }
    if (!(inp.afuePct > 0)) {
      return { title: "Enter your gas furnace AFUE (%) above to calculate your home's heating cost.", sub: emptySub };
    }
    if (!(r.loadMmbtu > 0)) {
      return { title: "Enter your heating load inputs above to calculate your home's heating cost.", sub: emptySub };
    }
    return null;
  }

  // ---------- share link / summary ----------
  function buildShareParams() {
    var inp = getInputs();
    var p = new URLSearchParams();
    if (inp.postal) p.set("state", inp.postal);
    p.set("elec", inp.elecPerKwh);
    p.set("gas", inp.gasPerTherm);
    p.set("mode", inp.mode);
    if (inp.mode === "estimate") {
      p.set("sqft", inp.sqft);
      p.set("hdd", inp.hdd);
      p.set("ins", inp.insulation);
    } else if (inp.mode === "bill") {
      p.set("bill", inp.bill);
      p.set("months", inp.months);
    } else {
      p.set("load", inp.loadMmbtu);
    }
    p.set("hspf2", inp.hspf2);
    p.set("afue", inp.afuePct);
    p.set("aux", Math.round(inp.auxShare * 100));
    if (inp.installedCostDiff !== null) p.set("install", inp.installedCostDiff);
    if (inp.heatPumpIncentive > 0) p.set("incentive", inp.heatPumpIncentive);
    return p;
  }
  function buildShareUrl() {
    var base = window.location.href.split("#")[0].split("?")[0];
    return base + "?" + buildShareParams().toString();
  }
  function buildSummaryText() {
    var inp = getInputs();
    var r = Calc.compute(inp);
    var empty = getEmptyState(inp, r);
    if (empty) return empty.title;
    var sObj = inp.postal === "US" ? null : stateByPostal(inp.postal);
    var place = inp.postal === "US" ? "U.S. average" : (sObj ? sObj.name : inp.postal);
    var modeText = inp.mode === "estimate" ? "estimated from home size & climate"
      : (inp.mode === "bill" ? "estimated from winter gas bill" : "entered directly");
    var lines = [];
    lines.push("Heat pump vs. gas furnace — estimated heating cost");
    lines.push("State: " + place + " | Electricity $" + inp.elecPerKwh.toFixed(4) + "/kWh, gas $" +
      inp.gasPerTherm.toFixed(4) + "/therm (EIA " + PERIOD + " annual state averages)");
    lines.push("Annual heating load: " + fmtNum(r.loadMmbtu, 1) + " MMBtu (" + modeText + ")");
    lines.push("Heat pump (HSPF2 " + fmtNum(inp.hspf2, 1) + "): " + fmtMoney(r.hpAnnual) + "/yr (" + fmtNum(r.hpKwh, 0) + " kWh)");
    lines.push("Gas furnace (" + fmtNum(inp.afuePct, 0) + "% AFUE): " + fmtMoney(r.gasAnnual) + "/yr (" + fmtNum(r.gasTherms, 0) + " therms)");
    if (r.cheaper === "heat_pump") lines.push("Annual difference: heat pump " + fmtMoney(Math.abs(r.annualDiff)) + " less per year");
    else if (r.cheaper === "gas") lines.push("Annual difference: gas furnace " + fmtMoney(Math.abs(r.annualDiff)) + " less per year");
    else lines.push("Annual difference: about the same");
    if (r.tcoHp10 !== null) {
      lines.push("Upfront: " + fmtMoney(inp.installedCostDiff) + " extra, minus " + fmtMoney(r.heatPumpIncentive) +
        " incentives = net " + fmtMoney(r.netUpfrontCost));
      lines.push("10-year TCO: heat pump " + fmtMoney(r.tcoHp10) + " vs gas furnace " + fmtMoney(r.tcoGas10) +
        (r.paybackYears !== null ? " | simple payback: " + (r.paybackYears === 0 ? "immediate" : fmtNum(r.paybackYears, 1) + " years")
          : " | no payback (heat pump costs more to run)"));
    }
    lines.push("Link: " + buildShareUrl());
    lines.push("Estimate only — not a quote. Data: EIA " + PERIOD + " annual averages, NOAA HDD 1991–2020.");
    return lines.join("\n");
  }

  function fallbackCopy(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (err) {
      return false;
    }
  }
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  // ---------- render ----------
  function applyResultVisibility(empty) {
    window.UEC_STATE = { valid: !empty, emptyMessage: empty ? empty.title : null };
    if (el.resultsEmpty) {
      el.resultsEmpty.hidden = !empty;
      el.resultsEmpty.classList.toggle("hidden", !empty);
      if (empty) {
        if (el.resultsEmptyTitle) el.resultsEmptyTitle.textContent = empty.title;
        if (el.resultsEmptySub) el.resultsEmptySub.textContent = empty.sub || "";
      }
    }
    if (el.resultsBody) el.resultsBody.classList.toggle("hidden", !!empty);
    if (el.copyBtn) el.copyBtn.disabled = !!empty;
    if (empty && el.copyStatus) el.copyStatus.textContent = "";
  }

  function render() {
    var inp = getInputs();
    var r = Calc.compute(inp);
    var empty = getEmptyState(inp, r);
    applyResultVisibility(empty);
    if (empty) return;

    // Load display
    el.loadDisplay.textContent = fmtNum(r.loadMmbtu, 1) + " MMBtu / yr" +
      (inp.mode === "estimate" ? " (estimated from home size and climate)"
        : (inp.mode === "bill" ? " (estimated from winter gas bill)" : " (entered directly)"));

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

    // 10-year TCO & payback (always visible)
    if (r.netUpfrontCost !== null) {
      el.tcoUpfront.textContent = fmtMoney(inp.installedCostDiff);
      el.tcoIncentive.textContent = "− " + fmtMoney(r.heatPumpIncentive);
      el.tcoNet.textContent = (r.netUpfrontCost < 0 ? "− " : "") + fmtMoney(Math.abs(r.netUpfrontCost));
      el.tcoHp.textContent = fmtMoney(r.tcoHp10);
      el.tcoGas.textContent = fmtMoney(r.tcoGas10);
      var tcoAbs = Math.abs(r.tcoDiff);
      if (r.tcoWinner === "tie") {
        el.tcoDiff.textContent = "About the same over 10 years";
      } else if (r.tcoWinner === "heat_pump") {
        el.tcoDiff.textContent = "Heat pump lower by " + fmtMoney(tcoAbs) + " over 10 years";
      } else {
        el.tcoDiff.textContent = "Gas furnace lower by " + fmtMoney(tcoAbs) + " over 10 years";
      }
      if (r.paybackYears !== null) {
        el.tcoPayback.textContent = r.paybackYears === 0
          ? "Immediate (net upfront cost is $0 or less)"
          : fmtNum(r.paybackYears, 1) + " years";
      } else {
        el.tcoPayback.textContent = "None — heat pump costs more to run at these inputs";
      }
    } else {
      el.tcoUpfront.textContent = "Not entered";
      el.tcoIncentive.textContent = inp.heatPumpIncentive > 0 ? "− " + fmtMoney(inp.heatPumpIncentive) : "Not entered";
      el.tcoNet.textContent = "Enter upfront cost to include";
      el.tcoHp.textContent = fmtMoney(r.hpTotal) + " (operating only)";
      el.tcoGas.textContent = fmtMoney(r.gasTotal) + " (operating only)";
      var opDiff = Math.abs(r.savingsTotal);
      var opWord = r.cheaper === "heat_pump" ? "Heat pump lower by " + fmtMoney(opDiff)
        : (r.cheaper === "gas" ? "Gas furnace lower by " + fmtMoney(opDiff) : "About the same");
      el.tcoDiff.textContent = opWord + " (operating only)";
      el.tcoPayback.textContent = "— (enter upfront cost)";
    }

    // Assumptions list
    var sName = inp.postal === "US" ? "the U.S. average" : (stateByPostal(inp.postal) || {}).name;
    var insLabel = el.insulation.options[el.insulation.selectedIndex] ? el.insulation.options[el.insulation.selectedIndex].text : inp.insulation;
    var loadLine;
    if (inp.mode === "estimate") {
      loadLine = "Annual heating load: " + fmtNum(r.loadMmbtu, 1) + " MMBtu = " + fmtNum(inp.sqft, 0) + " sq ft × " +
        fmtNum(Calc.UA_FACTORS[inp.insulation] || 0, 2) + " Btu/(h·°F·sq ft) × " + fmtNum(inp.hdd, 0) + " HDD × 24 h — " + insLabel;
    } else if (inp.mode === "bill") {
      loadLine = "Annual heating load: " + fmtNum(r.loadMmbtu, 1) + " MMBtu = " + fmtMoney(inp.bill) + " × " +
        fmtNum(inp.months, 0) + " months ÷ " + fmtMoney(inp.gasPerTherm, 3) + "/therm × " + fmtNum(inp.afuePct, 0) +
        "% AFUE × 0.1 MMBtu/therm (winter gas bill, heating only — enter the bill above)";
    } else {
      loadLine = "Annual heating load: " + fmtNum(r.loadMmbtu, 1) + " MMBtu (entered directly)";
    }
    var items = [
      "Electricity: " + fmtMoney(inp.elecPerKwh, 3) + "/kWh · Natural gas: " + fmtMoney(inp.gasPerTherm, 3) +
        "/therm" + (sName ? " (" + sName + " EIA " + PERIOD + " annual averages, editable above)" : ""),
      loadLine,
      "Heat pump: HSPF2 " + fmtNum(inp.hspf2, 1) + " → seasonal COP " + fmtNum(r.copSeasonal, 2) +
        "; backup resistance heat supplies " + fmtNum(inp.auxShare * 100, 0) + "% of the load",
      "Gas furnace: " + fmtNum(inp.afuePct, 0) + "% AFUE",
      "10-year totals are simple sums with constant prices (no inflation, discounting or maintenance)."
    ];
    if (r.netUpfrontCost !== null) {
      items.push("Upfront: " + fmtMoney(inp.installedCostDiff) + " extra − " + fmtMoney(r.heatPumpIncentive) +
        " incentives = net " + fmtMoney(r.netUpfrontCost) + "; 10-year TCO and simple payback are shown above.");
    }
    el.assumpList.innerHTML = items.map(function (t) {
      return "<li>" + t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;") + "</li>";
    }).join("");
  }

  // ---------- URL parameters (shareable links) ----------
  function applyQueryParams() {
    var qp;
    try { qp = new URLSearchParams(window.location.search); } catch (err) { return; }
    var stateParam = qp.get("state");
    if (stateParam && (stateParam.toUpperCase() === "US" || stateByPostal(stateParam.toUpperCase()))) {
      applyJurisdiction(stateParam.toUpperCase());
    }
    function num(key) {
      var v = qp.get(key);
      if (v === null || v === "") return null;
      var n = parseFloat(v);
      return isFinite(n) ? n : null;
    }
    var v;
    if ((v = num("elec")) !== null) el.elec.value = String(v);
    if ((v = num("gas")) !== null) el.gas.value = String(v);
    if ((v = num("hdd")) !== null) el.hdd.value = String(v);
    if ((v = num("sqft")) !== null) el.sqft.value = String(v);
    var ins = qp.get("ins");
    if (ins === "well" || ins === "average" || ins === "poor") el.insulation.value = ins;
    var mode = qp.get("mode");
    if (mode === "estimate" || mode === "bill" || mode === "direct") setLoadMode(mode);
    if ((v = num("bill")) !== null) el.winterBill.value = String(v);
    if ((v = num("months")) !== null) el.billMonths.value = String(v);
    if ((v = num("load")) !== null) el.loadDirect.value = String(v);
    if ((v = num("hspf2")) !== null) { el.hspf2.value = String(v); syncHpPreset(); }
    if ((v = num("afue")) !== null) { el.afue.value = String(v); syncAfuePreset(); }
    if ((v = num("aux")) !== null) el.auxShare.value = String(v);
    if ((v = num("install")) !== null) el.installDiff.value = String(v);
    if ((v = num("incentive")) !== null) el.hpIncentive.value = String(v);
  }

  // ---------- events ----------
  el.state.addEventListener("change", function () {
    applyJurisdiction(el.state.value);
    render();
  });
  [el.elec, el.gas, el.hdd, el.sqft, el.loadDirect, el.winterBill, el.billMonths,
    el.auxShare, el.installDiff, el.hpIncentive].forEach(function (node) {
    if (node) node.addEventListener("input", render);
  });
  el.insulation.addEventListener("change", render);

  el.hpPreset.addEventListener("change", function () {
    if (el.hpPreset.value !== "custom") { el.hspf2.value = el.hpPreset.value; render(); }
  });
  el.afuePreset.addEventListener("change", function () {
    if (el.afuePreset.value !== "custom") { el.afue.value = el.afuePreset.value; render(); }
  });
  el.hspf2.addEventListener("input", function () { syncHpPreset(); render(); });
  el.afue.addEventListener("input", function () { syncAfuePreset(); render(); });
  el.loadModeRadios.forEach(function (r) {
    r.addEventListener("change", function () { setLoadMode(getLoadMode()); render(); });
  });
  el.resetBtn.addEventListener("click", function () {
    applyDefaultEfficiencies();
    applyJurisdiction(el.state.value);
    if (el.copyStatus) el.copyStatus.textContent = "";
    render();
  });
  if (el.copyBtn) {
    el.copyBtn.addEventListener("click", function () {
      var inp = getInputs();
      var empty = getEmptyState(inp, Calc.compute(inp));
      if (empty) {
        if (el.copyStatus) el.copyStatus.textContent = empty.title;
        return;
      }
      var text = buildSummaryText();
      copyText(text).then(function (ok) {
        if (el.copyStatus) el.copyStatus.textContent = ok ? "Copied summary & link to clipboard." : "Copy failed — select the text manually.";
      });
    });
  }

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
  applyQueryParams();
  render();

  window.UEC_APP = {
    getInputs: getInputs,
    render: render,
    getState: function () { return Calc.compute(getInputs()); },
    getEmptyState: function () { var inp = getInputs(); return getEmptyState(inp, Calc.compute(inp)); },
    buildShareUrl: buildShareUrl,
    buildSummaryText: buildSummaryText
  };
  window.__UEC_READY = true;
})();
