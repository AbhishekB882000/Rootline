/* EVAC Testing UI - plain JS, no build step. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const S = { cat: null, profile: null, check: null, group: null, expanded: new Set(), runSel: null, results: [], seq: 0 };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body });
  let data = {};
  try { data = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) {
    const err = new Error([data.error || (data.problems || []).join("; ") || r.statusText, data.fix].filter(Boolean).join(" "));
    err.code = data.code;
    throw err;
  }
  return data;
}
function alertBox(text, level = "warning") {
  const d = document.createElement("div");
  d.className = "alert " + level;
  d.innerHTML = `<span>${esc(text)}</span><button class="btn small">Dismiss</button>`;
  d.querySelector("button").onclick = () => d.remove();
  $("#alerts").appendChild(d);
  while ($("#alerts").children.length > 4) $("#alerts").firstChild.remove();
}
const badge = (v) => `<span class="badge v-${esc(String(v).split(" ")[0])}">${esc(v)}</span>`;

/* ------------------------------------------------------------------ navigation */
$$(".tab").forEach((b) => b.onclick = () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + b.dataset.page));
  if (b.dataset.page === "results") loadRuns();
  if (b.dataset.page === "run") resizePlots();
});
$$(".subtab").forEach((b) => b.onclick = () => {
  $$(".subtab").forEach((x) => x.classList.toggle("active", x === b));
  $$(".sub").forEach((p) => p.classList.toggle("active", p.id === "sub-" + b.dataset.sub));
});

/* ------------------------------------------------------------------ configure */
async function init() {
  S.cat = await api("/api/catalogue");
  await loadNetwork();
  const errs = S.cat.issues.filter((i) => i.severity === "error");
  if (errs.length) alertBox(`Catalogue: ${errs.length} error(s) - those tests are NOT RUN. First: ${errs[0].test_id} ${errs[0].message}`, "danger");
  $("#variantSelect").innerHTML = Object.keys(S.cat.variants).map((v) => `<option>${esc(v)}</option>`).join("");
  S.group = S.cat.groups[0];   // before the profile check renders the test list
  renderGroups();
  await refreshProfiles();
  let last = "default";
  try { last = localStorage.getItem("evac.profile") || "default"; } catch (e) { /* storage off */ }
  const names = $$("#profileSelect option").map((o) => o.value);
  await loadProfile(names.includes(last) ? last : names[0] || "default");
  renderTests();
  connectStream();
  setInterval(pollStatus, 2000);
  pollStatus();
}
async function refreshProfiles() {
  const p = await api("/api/profiles");
  $("#profileSelect").innerHTML = p.profiles.map((n) => `<option>${esc(n)}</option>`).join("");
}
async function loadProfile(name) {
  S.profile = await api("/api/profiles/" + encodeURIComponent(name));
  $("#profileSelect").value = name;
  $("#profileName").value = name;
  try { localStorage.setItem("evac.profile", name); } catch (e) { /* storage off */ }
  if (!S.cat.variants[S.profile.variant]) S.profile.variant = Object.keys(S.cat.variants)[0];
  $("#variantSelect").value = S.profile.variant;
  $("#modeSelect").value = S.profile.mode || "real";
  renderLimits(); renderCfg(); renderInstruments(); renderRunOpts();
  await recheck();
}
$("#btnLoad").onclick = () => loadProfile($("#profileSelect").value).catch((e) => alertBox(e.message, "danger"));
$("#btnSave").onclick = async () => {
  const name = $("#profileName").value.trim();
  if (!name) return alertBox("Give the profile a name");
  try {
    const r = await api("/api/profiles/" + encodeURIComponent(name), { method: "POST", body: S.profile });
    await refreshProfiles(); $("#profileSelect").value = name;
    alertBox(`Saved ${r.path}` + (r.problems.length ? ` (${r.problems.length} warning(s))` : ""), "ok");
  } catch (e) { alertBox("Not saved: " + e.message, "danger"); }
};
$("#variantSelect").onchange = (e) => { S.profile.variant = e.target.value; recheck(); };
$("#modeSelect").onchange = (e) => { S.profile.mode = e.target.value; renderInstruments(); recheck(); };
$("#btnStart").onclick = () => {
  if (S.profile.mode === "sim" || setupSkipped()) startRun();
  else openSetup();
};
async function startRun() {
  try {
    const r = await api("/api/run/start", { method: "POST", body: { profile: S.profile } });
    alertBox("Run started: " + r.folder, "ok");
    $$(".tab").find((t) => t.dataset.page === "run").click();
  } catch (e) {
    // No Rootline data folder: every run is saved there, so nothing started. Offer to choose it.
    if (e.code === "data_root_not_set" && confirm(e.message + "\n\nChoose the data folder now?")) {
      try {
        await api("/api/data-root/pick", { method: "POST", body: {} });
        return startRun();
      } catch (e2) { alertBox("No data folder: " + e2.message, "danger"); return; }
    }
    alertBox("Run not started: " + e.message, "danger");
  }
}

let checkTimer = null;
function recheck() {
  clearTimeout(checkTimer);
  return new Promise((res) => {
    checkTimer = setTimeout(async () => {
      try {
        S.check = await api("/api/profile/check", { method: "POST", body: S.profile });
        $("#problems").innerHTML = S.check.problems.map((p) => `<div>${esc(p)}</div>`).join("");
        const f = S.check.flags || {};
        $("#flags").textContent = Object.keys(f).length ? "Features: " + Object.entries(f).filter(([k, v]) => typeof v === "boolean").map(([k, v]) => `${k} ${v ? "yes" : "no"}`).join(" · ") : "";
        renderTests();
      } catch (e) { alertBox(e.message, "danger"); }
      res();
    }, 150);
  });
}

function renderGroups() {
  $("#groupTabs").innerHTML = S.cat.groups.map((g) => `<button class="chip ${g === S.group ? "active" : ""}" data-g="${esc(g)}">${esc(g)}</button>`).join("");
  $$("#groupTabs .chip").forEach((c) => c.onclick = () => { S.group = c.dataset.g; renderGroups(); renderTests(); });
}
function selected(id) { return S.check && S.check.tests[id] ? S.check.tests[id].selected : false; }
function renderTests() {
  if (!S.check) return;
  const q = $("#testFilter").value.toLowerCase();
  const rows = [];
  for (const t of S.cat.tests.filter((t) => t.group === S.group)) {
    if (q && !(t.id + " " + t.name).toLowerCase().includes(q)) continue;
    const st = S.check.tests[t.id] || {};
    const kids = S.cat.children[t.id] || [];
    const status = st.reason ? esc(st.reason) : (t.kind !== "normal" ? `<span class="muted">${esc(t.kind)}</span>` : "");
    const expander = kids.length ? ` <button class="btn small" data-exp="${esc(t.id)}">${S.expanded.has(t.id) ? "hide" : "show"} ${kids.length}</button>` : "";
    rows.push(`<tr class="${st.applicable ? "" : "na"}" title="${esc(st.reason || "")}">
      <td><input type="checkbox" data-id="${esc(t.id)}" ${st.selected ? "checked" : ""} ${st.applicable ? "" : "disabled"}></td>
      <td>${esc(t.id)}${expander}</td><td>${esc(t.name)}${t.description ? `<div class="desc small">${esc(t.description)}</div>` : `<div class="small warn-t">No description</div>`}${t.note ? `<div class="muted small">Note: ${esc(t.note)}</div>` : ""}</td>
      <td class="lvl">${esc(t.level)}</td><td class="small">${esc((t.instruments || []).join(", "))}</td><td class="small">${status}</td></tr>`);
    if (S.expanded.has(t.id)) {
      for (const k of kids) {
        const ks = S.check.tests[k.id] || {};
        rows.push(`<tr class="child ${ks.applicable ? "" : "na"}"><td><input type="checkbox" data-id="${esc(k.id)}" ${ks.selected ? "checked" : ""} ${ks.applicable ? "" : "disabled"}></td>
          <td class="small">${esc(k.id)}</td><td class="small">${esc(k.name)}</td><td></td><td></td><td class="small">${esc(ks.reason || "")}</td></tr>`);
      }
    }
  }
  $("#testTable tbody").innerHTML = rows.join("") || `<tr><td colspan="6" class="muted">No tests</td></tr>`;
  $$("#testTable input[type=checkbox]").forEach((c) => c.onchange = () => { S.profile.selection[c.dataset.id] = c.checked; recheck(); });
  $$("#testTable [data-exp]").forEach((b) => b.onclick = () => { const id = b.dataset.exp; S.expanded.has(id) ? S.expanded.delete(id) : S.expanded.add(id); renderTests(); });
}
$("#testFilter").oninput = () => renderTests();
$("#selAll").onclick = () => { S.cat.tests.filter((t) => t.group === S.group).forEach((t) => { if ((S.check.tests[t.id] || {}).applicable) S.profile.selection[t.id] = true; }); recheck(); };
$("#selNone").onclick = () => { S.cat.tests.filter((t) => t.group === S.group).forEach((t) => { S.profile.selection[t.id] = false; }); recheck(); };

function limitProblem(def, v) {
  if (Array.isArray(def.default) || Array.isArray(v)) return Array.isArray(v) && v.length && v.every((x) => typeof x === "number") ? "" : "a list of numbers";
  if (typeof v !== "number" || !isFinite(v)) return "a number";
  if (def.min != null && v < def.min) return `>= ${def.min}`;
  if (def.max != null && v > def.max) return `<= ${def.max}`;
  return "";
}
function renderLimits() {
  const rows = Object.values(S.cat.limits).map((l) => {
    const has = Object.prototype.hasOwnProperty.call(S.profile.limits, l.key);
    const val = has ? JSON.stringify(S.profile.limits[l.key]) : "";
    const allowed = l.min != null || l.max != null ? `${l.min ?? ""} .. ${l.max ?? ""}` : "";
    const dflt = l.default === null ? `<span class="err">null (to fill)</span>` : esc(JSON.stringify(l.default));
    return `<tr><td class="mono">${esc(l.key)}</td><td>${dflt}</td><td><input data-k="${esc(l.key)}" value="${esc(val)}" size="12" placeholder="default"></td>
      <td>${esc(l.unit)}</td><td class="small">${esc(allowed)}</td><td class="small muted">${esc(l.src)}</td></tr>`;
  });
  $("#limitTable tbody").innerHTML = rows.join("");
  $$("#limitTable input").forEach((inp) => inp.onchange = () => {
    const k = inp.dataset.k, txt = inp.value.trim();
    if (!txt) { delete S.profile.limits[k]; inp.classList.remove("bad"); inp.title = ""; recheck(); return; }
    let v; try { v = JSON.parse(txt); } catch (e) { inp.classList.add("bad"); inp.title = "not a number"; return; }
    const p = limitProblem(S.cat.limits[k], v);
    inp.classList.toggle("bad", !!p); inp.title = p ? "must be " + p : "";
    if (!p) { S.profile.limits[k] = v; recheck(); }
  });
}
function renderCfg() {
  const users = {};
  for (const t of S.cat.tests) for (const k of t.cfg_keys) (users[k] = users[k] || []).push(t.id);
  const keys = [...new Set([...S.cat.cfg_keys, ...Object.keys(S.profile.cfg)])].sort();
  $("#cfgTable tbody").innerHTML = keys.map((k) => {
    const v = S.profile.cfg[k];
    return `<tr><td class="mono">${esc(k)}</td><td><textarea data-k="${esc(k)}" rows="1" cols="46">${v == null ? "" : esc(JSON.stringify(v))}</textarea></td>
      <td class="small muted">${esc((users[k] || []).slice(0, 8).join(", "))}</td></tr>`;
  }).join("");
  $$("#cfgTable textarea").forEach((ta) => ta.onchange = () => {
    const k = ta.dataset.k, txt = ta.value.trim();
    if (!txt) { S.profile.cfg[k] = null; ta.classList.remove("bad"); recheck(); return; }
    try { S.profile.cfg[k] = JSON.parse(txt); ta.classList.remove("bad"); recheck(); }
    catch (e) { ta.classList.add("bad"); ta.title = 'not JSON: write text as "text"'; }
  });
}
const INST_LABEL = { uart: "UART (USB-serial)", ble: "Bluetooth (BLE)", modbus: "RS485 #2: Energy meter",
  load: "CAN load (IXXAT)", scope: "Oscilloscope (VISA)", ev: "RS485 #1: IO card (EV state)", leak: "Leakage injection", io: "IO board",
  mains: "Mains switch", acsrc: "AC source", csms: "OCPP mock CSMS", rms: "RMS (MQTT)", net: "OCPP network (Wi-Fi / SIM)", prog: "ST-Link programmer",
  manual: "Engineer prompts" };
const IMPL_LABEL = { serial: "USB-serial adapter", rootline_bluetooth: "This PC's Bluetooth", pymodbus: "RS485 (Modbus RTU)",
  rootline_load_sim: "IXXAT CAN (Load_Sim)", visa_keysight: "Keysight scope (VISA)", manual: "Manual: prompt me during the run",
  emulator_board: "EV emulator board (not built yet)", io_board: "IO board (not built yet)", builtin: "Built-in mock CSMS",
  rootline_rms: "RMS broker (MQTT)", windows_hotspot: "Windows mobile hotspot", rootline_ev_simulator: "RS485 (IO card, EV_Simulator)", stm32cubeprog_cli: "STM32CubeProgrammer CLI", ui: "Dialog in this page", sim: "Simulated" };
/** Instruments with a connection to set up; the rest are bench actions done by the engineer when prompted. */
const CONNECTABLE = ["uart", "ble", "ev", "modbus", "load", "scope", "prog", "csms", "rms", "net"];
/** Scanners that are quick enough to run as soon as the page opens. */
const AUTO_SCAN = ["uart", "ev", "modbus", "prog", "csms"];
const BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600];
const FIELDS = {
  uart: { port: { label: "COM port", scan: true, need: true }, baud: { label: "Baud rate", options: BAUDS } },
  ble: { address: { label: "Charger", scan: true, need: true, help: "Scan and pick the charger, or type its BLE name below." },
    name: { label: "BLE name", text: true }, scan_timeout_s: { label: "Scan time (s)", num: true } },
  ev: { port: { label: "COM port", scan: true, need: true, help: "USB-RS485 converter #1, wired to the IO card. Which relays give 12 / 9 / 6 V is set in the EV Simulator tool (Voltage map)." },
    slave_id: { label: "Slave ID", options: [[112, "0x70 (112)"]] }, baud: { label: "Baud rate", options: [2400, 4800, 9600, 19200, 38400] } },
  modbus: { port: { label: "COM port", scan: true, need: true, help: "USB-RS485 converter #2, wired to the energy meter. Not the IO card's converter." },
    baud: { label: "Baud rate", options: [2400, 4800, 9600, 19200, 38400] }, slave: { label: "Slave ID", num: true },
    parity: { label: "Parity", options: [["N", "None"], ["E", "Even"], ["O", "Odd"]] }, map: { label: "Meter model", scan: true } },
  load: { interface: { label: "Interface", options: [["ixxat", "IXXAT"]] }, channel: { label: "CAN channel", scan: true },
    address: { label: "Load address", num: true } },
  scope: { resource: { label: "Scope", scan: true, need: true, help: "USB scopes appear after Scan; a LAN scope can be typed as TCPIP0::<ip>::INSTR." },
    cp_channel: { label: "CP channel", options: [1, 2, 3, 4] }, vout_channel: { label: "Output channel", options: [1, 2, 3, 4] },
    probe: { label: "Probe", options: [[1, "1:1"], [10, "10:1"], [100, "100:1"]] } },
  prog: { cli_path: { label: "Programmer CLI", scan: true, auto: true, help: "Found automatically when STM32CubeProgrammer is installed." },
    port: { label: "Connection", options: [["SWD", "SWD"], ["JTAG", "JTAG"]] }, extra_args: { label: "Extra arguments", text: true } },
  csms: { public_host: { label: "This PC's address", scan: true, need: true, help: "The charger connects to ws://<this address>:<port>/ocpp." },
    port: { label: "WebSocket port", num: true }, http_port: { label: "File server port", num: true },
    security_profile: { label: "Security profile", options: [0, 1, 2, 3] }, tls: { label: "TLS (wss)", options: [[false, "Off"], [true, "On"]] },
    host: { label: "Listen on", options: [["adapter", "Bench network adapter (below)"], ["127.0.0.1", "This PC only"]],
      help: "Chargers can connect only through the bench network adapter (Wi-Fi mode: this PC's hotspot adapter)." } },
  rms: { rms_url: { label: "Broker URL", text: true, need: true }, rms_port: { label: "Port", num: true },
    ca_path: { label: "CA certificate", text: true, help: "Root CA file (e.g. Prod_RMS_Certs/mqtts_rootca_cert.txt). TC_02 installs it on the charger over BLE; the charger reboots after it." },
    cert_path: { label: "Client certificate", text: true, help: "Client certificate for the charger's client ID (e.g. Prod_RMS_Certs/mqtts_client_cert.txt)." },
    key_path: { label: "Client key", text: true, help: "Client private key (e.g. Prod_RMS_Certs/mqtts_client_key.txt)." }, mac_address: { label: "Charger MAC", text: true }, fota_topic: { label: "FOTA topic", text: true } },
  mains: { off_s: { label: "Off time (s)", num: true } },
};
/** Instruments that own a COM port (and the drivers that use it): two RS485 buses plus the UART. Same as profile.SERIAL_PORT_USERS. */
const PORT_USERS = { ev: ["RS485 #1 (IO card)", ["rootline_ev_simulator"]], modbus: ["RS485 #2 (energy meter)", ["pymodbus"]],
  uart: ["UART", ["serial"]] };
const RS485 = ["ev", "modbus"];
/** Labels of the other instruments set to this COM port. */
function portTakenBy(name, port) {
  const p = String(port ?? "").trim().toUpperCase();
  if (!p) return [];
  return Object.entries(PORT_USERS).filter(([n, [, impls]]) => n !== name && impls.includes(inst(n).impl)
    && String(inst(n).port ?? "").trim().toUpperCase() === p).map(([, [label]]) => label);
}
const SCAN = {};          // instrument -> last scan result {fields, message}
const TESTED = {};        // instrument -> last Test connection result {ok, message}
const OPTS = {};          // select id -> option list
let optSeq = 0;

const inst = (name) => (S.profile.instruments[name] = S.profile.instruments[name] || {});
/* ---- where the mock CSMS listens (config.json network, shared with the OCPP tool) [B5-003] */
let NETWORK = null;
async function loadNetwork() {
  try { NETWORK = await api("/api/network"); } catch (e) { NETWORK = { adapters: [], problem: e.message }; }
}
function csmsNetHtml(sim) {
  if (!NETWORK) return "";
  const dis = sim ? "disabled" : "", n = NETWORK;
  const opts = n.adapters.map((a) => `<option value="${esc(a.ip)}" ${a.ip === n.adapter_ip ? "selected" : ""}>${esc(a.label)}</option>`);
  if (n.adapter_ip && !n.adapters.some((a) => a.ip === n.adapter_ip)) opts.push(`<option value="${esc(n.adapter_ip)}" selected>${esc(n.adapter_ip)} (not on this PC now)</option>`);
  return `<div class="kv"><span>Bench network adapter</span><select data-csmsnet ${dis}><option value="">- choose -</option>${opts.join("")}</select></div>`
    + `<div class="kv"><span></span><label><input type="checkbox" data-allowall ${n.allow_all ? "checked" : ""} ${dis}> Allow all networks</label></div>`
    + (n.allow_all ? '<div class="help err">Listening on ALL networks: any device on any network this PC is on can reach the mock CSMS. Untick this when the test is done.</div>' : "")
    + (n.problem ? `<div class="help err">${esc(n.problem)}</div>` : "")
    + '<div class="help">Only the charger under test (cfg.dut_serial, cfg.ocpp_cpid or the ID read over BLE) may connect; others are refused.</div>';
}
async function saveNetwork(card, adapterIp, allowAll) {
  try { NETWORK = await api("/api/network", { method: "POST", body: { adapter_ip: adapterIp || null, allow_all: allowAll } }); }
  catch (e) { NETWORK = { ...NETWORK, problem: e.message }; }
  renderCardsFor("csms");
}
/* ---- OCPP network (cfg.net_mode): the selected one is used, the other is skipped entirely */
const NET_MODES = [["sim", "SIM (cellular): the charger's own SIM"], ["wifi", "Wi-Fi: this PC's mobile hotspot"]];
const cfgOf = () => (S.profile.cfg = S.profile.cfg || {});
function netMode() {
  const m = String(cfgOf().net_mode ?? "wifi").trim().toLowerCase();
  return ["sim", "cellular", "gsm", "lte", "4g"].includes(m) ? "sim" : "wifi";
}
function netExtraHtml(sim) {
  const mode = netMode(), cfg = cfgOf(), dis = sim ? "disabled" : "";
  const sel = `<div class="kv"><span>Network for OCPP</span><select data-netmode ${dis}>${NET_MODES.map(([v, l]) =>
    `<option value="${v}" ${v === mode ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div>`;
  const inp = (k, label, help, ph) => `<div class="kv"><span>${esc(label)}</span><input data-cfg="${k}" value="${esc(cfg[k] ?? "")}" placeholder="${esc(ph || "")}" ${dis}></div>`
    + (help ? `<div class="help">${esc(help)}</div>` : "");
  if (mode === "sim") {
    return sel + inp("ocpp_public_url", "Public OCPP URL", "Optional ws:// or wss:// address the charger reaches over its SIM; empty = a Cloudflare quick tunnel to the mock CSMS.", "automatic (tunnel)")
      + '<div class="help">SIM mode: the PC hotspot is not used and every Wi-Fi step (hotspot, Wi-Fi credentials, Wi-Fi join, Wi-Fi status checks) is skipped. Tests that run on Wi-Fi only are SKIPPED.</div>';
  }
  return sel + inp("hotspot_ssid", "Hotspot SSID", "", "the PC's own")
    + inp("hotspot_password", "Hotspot password", "", "the PC's own")
    + inp("hotspot_band", "Hotspot band", "2.4 or 5 (the charger needs 2.4 GHz)", "2.4")
    + '<div class="help">Wi-Fi mode: the charger is given these credentials over BLE and OCPP runs over this hotspot. SIM steps and checks are skipped.</div>';
}
const sameVal = (a, b) => String(a ?? "") === String(b ?? "");
function fieldMeta(name, f) { return (FIELDS[name] || {})[f] || { label: f, text: true }; }
function fieldOrder(name) {
  const known = Object.keys(FIELDS[name] || {});
  const all = Object.keys(S.cat.instrument_defaults[name] || {}).filter((k) => k !== "impl");
  return known.filter((k) => all.includes(k)).concat(all.filter((k) => !known.includes(k)));
}
function selectHtml(name, f, cur, list) {
  const id = "o" + (++optSeq);
  OPTS[id] = list;
  const hit = list.some((o) => !o.other && !o.none && sameVal(o.value, cur));
  return `<select data-opt="${id}" data-f="${esc(f)}">${list.map((o, i) => {
    const sel = o.none ? (cur === "" || cur == null) : o.other ? (!hit && cur !== "" && cur != null) : sameVal(o.value, cur);
    const label = o.other && sel ? `${cur} (typed)` : o.label;
    return `<option value="${i}" ${sel ? "selected" : ""}>${esc(label)}</option>`;
  }).join("")}</select>`;
}
function fieldHtml(name, f, sim) {
  const m = fieldMeta(name, f), cur = inst(name)[f];
  let ctrl;
  if (m.scan) {
    const found = ((SCAN[name] || {}).fields || {})[f] || [];
    const noneLabel = m.auto && found.length ? `Automatic: ${found[0].label}` : found.length ? "- pick -" : "- not set -";
    const saved = cur !== "" && cur != null && !found.some((o) => sameVal(o.value, cur)) ? [{ value: cur, label: String(cur) }] : [];
    const list = [{ none: true, label: noneLabel }].concat(saved,
      found.map((o) => {
        const taken = f === "port" && PORT_USERS[name] ? portTakenBy(name, o.value) : [];
        return { value: o.value, label: taken.length ? `${o.label} (in use: ${taken.join(", ")})` : o.label, set: o.set };
      }), [{ other: true, label: "Type it in..." }]);
    ctrl = `<div class="pick">${selectHtml(name, f, cur, list)}<button class="btn small" data-scan="${esc(name)}" ${sim ? "disabled" : ""}>${esc(m.scanText || "Scan")}</button></div>`;
  } else if (m.options) {
    const list = m.options.map((o) => Array.isArray(o) ? { value: o[0], label: o[1] } : { value: o, label: String(o) })
      .concat([{ other: true, label: "Other..." }]);
    ctrl = selectHtml(name, f, cur, list);
  } else {
    ctrl = `<input data-f="${esc(f)}" data-num="${m.num ? 1 : ""}" value="${esc(cur ?? "")}" placeholder="${m.need ? "required" : ""}">`;
  }
  return `<div class="kv"><span>${esc(m.label)}${m.need ? ' <b class="req">*</b>' : ""}</span>${ctrl}</div>`
    + (m.help ? `<div class="help">${esc(m.help)}</div>` : "");
}
function missingNeeded(name) {
  const s = inst(name);
  if (name === "ble") return s.address || s.name ? [] : ["Charger"];
  return Object.entries(FIELDS[name] || {}).filter(([f, m]) => m.need && (s[f] === "" || s[f] == null)).map(([, m]) => m.label);
}
function statusHtml(name, sim) {
  if (sim) return '<span class="muted">Dry run: simulated</span>';
  const impl = inst(name).impl;
  if (impl === "manual" || impl === "ui") return '<span class="muted">Manual: you will be prompted (or asked for readings) during the run.</span>';
  if (impl === "io_board" || impl === "emulator_board") return '<span class="err">This board is not built yet: choose Manual.</span>';
  const clash = PORT_USERS[name] && (PORT_USERS[name][1].includes(impl)) ? portTakenBy(name, inst(name).port) : [];
  if (clash.length) return `<span class="err">${esc(String(inst(name).port))} is also set for ${esc(clash.join(", "))}: each needs its own port.</span>`;
  const t = TESTED[name];
  if (t) return `<span class="${t.ok ? "ok" : "err"}">${t.ok ? "✓ " : "✕ "}${esc(t.message)}</span>`;
  const miss = missingNeeded(name);
  if (miss.length) return `<span class="warn-t">Not set up: ${esc(miss.join(", "))}. Tests that need it fall back to a prompt or are NOT RUN.</span>`;
  return '<span class="muted">Ready: press Test connection to check it.</span>';
}
function cardHtml(name, sim) {
  const spec = S.cat.instruments[name] || {};
  const cur = inst(name);
  if (!cur.impl) cur.impl = (S.cat.instrument_defaults[name] || {}).impl || (spec.impl || [])[0];
  const impls = (spec.impl || []).filter((i) => i !== "sim" || sim);
  const netSim = name === "net" && netMode() === "sim";
  const connectable = CONNECTABLE.includes(name) && !["manual", "ui", "io_board", "emulator_board"].includes(cur.impl) && !netSim;
  const scanMsg = (SCAN[name] || {}).message;
  return `<div class="card${connectable ? "" : " card-manual"}" data-inst="${esc(name)}">
    <h4><span>${esc(INST_LABEL[name] || name)}</span>${connectable ? `<button class="btn small" data-test="${esc(name)}" ${sim ? "disabled" : ""}>Test connection</button>` : ""}</h4>
    ${name === "net" ? netExtraHtml(sim) : ""}
    ${name === "csms" ? csmsNetHtml(sim) : ""}
    ${impls.length > 1 && !netSim ? `<div class="kv"><span>${RS485.includes(name) ? "Connection type" : "Driver"}</span><select data-impl ${sim ? "disabled" : ""}>${impls.map((i) => `<option value="${esc(i)}" ${i === cur.impl ? "selected" : ""}>${esc(IMPL_LABEL[i] || i)}</option>`).join("")}</select></div>` : ""}
    ${connectable || name === "mains" ? fieldOrder(name).map((f) => fieldHtml(name, f, sim)).join("") : ""}
    ${scanMsg && connectable ? `<div class="help warn-t">${esc(scanMsg)}</div>` : ""}
    <div class="test-result">${netSim ? '<span class="muted">Not used: SIM mode. The hotspot and all Wi-Fi configuration and tests are skipped.</span>' : statusHtml(name, sim)}</div></div>`;
}
function setField(name, f, v) {
  inst(name)[f] = v; delete TESTED[name];
  if (PORT_USERS[name] && (f === "port" || f === "impl")) {
    // the other port owners show "in use" / clash notes that depend on this one
    setTimeout(() => Object.keys(PORT_USERS).filter((n) => n !== name).forEach(renderCardsFor), 0);
    recheck();
  }
}
function typed(m, v) {
  const t = v.trim();
  if (!m.text && /^-?\d+(\.\d+)?$/.test(t) && !(m.label || "").includes("COM")) return Number(t);
  return t;
}
function bindCard(card) {
  const name = card.dataset.inst, sim = S.profile.mode === "sim";
  const redraw = () => { renderCardsFor(name); };
  const implSel = $("[data-impl]", card);
  if (implSel) implSel.onchange = () => { setField(name, "impl", implSel.value); redraw(); };
  $$("select[data-opt]", card).forEach((sel) => sel.onchange = () => {
    const f = sel.dataset.f, o = OPTS[sel.dataset.opt][sel.value], m = fieldMeta(name, f);
    if (o.other) {
      const v = window.prompt(`${INST_LABEL[name] || name}: ${m.label}`, inst(name)[f] ?? "");
      if (v !== null && v.trim() !== "") setField(name, f, typed(m, v));
    } else if (o.none) setField(name, f, "");
    else if (o.set) { Object.entries(o.set).forEach(([k, v]) => setField(name, k, v)); }
    else setField(name, f, o.value);
    redraw();
  });
  $$("input[data-f]", card).forEach((inp) => inp.onchange = () => {
    setField(name, inp.dataset.f, inp.dataset.num ? typed({}, inp.value) : inp.value.trim());
    redraw();
  });
  $$("[data-scan]", card).forEach((b) => b.onclick = () => scanInstrument(name, true));
  const cn = $("[data-csmsnet]", card), aa = $("[data-allowall]", card);
  if (cn) cn.onchange = () => saveNetwork(card, cn.value, aa ? aa.checked : false);
  if (aa) aa.onchange = () => saveNetwork(card, cn ? cn.value : NETWORK.adapter_ip, aa.checked);
  const nm = $("[data-netmode]", card);
  if (nm) nm.onchange = () => {
    cfgOf().net_mode = nm.value;
    TESTED.net = undefined;
    renderCardsFor("net");
    recheck();
    if (typeof renderCfg === "function") { try { renderCfg(); } catch (e) { /* cfg table not shown */ } }
  };
  $$("input[data-cfg]", card).forEach((inp) => inp.onchange = () => {
    const v = inp.value.trim();
    cfgOf()[inp.dataset.cfg] = v === "" ? null : v;
    recheck();
  });
  $$("[data-test]", card).forEach((b) => b.onclick = async () => {
    $(".test-result", card).innerHTML = '<span class="muted">Testing...</span>';
    try {
      const r = await api("/api/instrument/test", { method: "POST", body: { name, settings: inst(name), profile: S.profile } });
      TESTED[name] = { ok: r.ok, message: r.message };
    } catch (e) { TESTED[name] = { ok: false, message: e.message }; }
    redraw();
  });
  if (sim) $$("input, select", card).forEach((x) => { x.disabled = true; });
}
/** Redraws this instrument's card wherever it is shown (Instruments tab and the pre-run dialog). */
function renderCardsFor(name) {
  const sim = S.profile.mode === "sim";
  $$(`.card[data-inst="${name}"]`).forEach((card) => {
    const tmp = document.createElement("div");
    tmp.innerHTML = cardHtml(name, sim);
    const fresh = tmp.firstElementChild;
    card.replaceWith(fresh);
    bindCard(fresh);
  });
}
async function scanInstrument(name, clicked) {
  if (S.profile.mode === "sim") return;
  $$(`.card[data-inst="${name}"] [data-scan]`).forEach((b) => { b.disabled = true; b.textContent = "Scanning..."; });
  try {
    SCAN[name] = await api("/api/discover/" + name, { method: "POST", body: { settings: inst(name) } });
    // pick the only choice automatically when nothing is set yet
    for (const [f, opts] of Object.entries(SCAN[name].fields || {})) {
      const cur = inst(name)[f];
      // on page load only this PC's address is picked: one COM port could belong to the UART or the meter
      const auto = clicked ? !["map", "cli_path"].includes(f) : f === "public_host";
      if ((cur === "" || cur == null) && opts.length === 1 && auto) {
        if (opts[0].set) Object.entries(opts[0].set).forEach(([k, v]) => setField(name, k, v)); else setField(name, f, opts[0].value);
      }
    }
  } catch (e) { SCAN[name] = { fields: {}, message: "Scan failed: " + e.message }; }
  renderCardsFor(name);
}
function cardsSection(names, sim) { return names.map((n) => cardHtml(n, sim)).join(""); }
function renderInstruments() {
  const sim = S.profile.mode === "sim";
  const names = Object.keys(S.cat.instruments);
  const bus = RS485.filter((n) => names.includes(n));
  const conn = names.filter((n) => CONNECTABLE.includes(n) && !RS485.includes(n));
  const bench = names.filter((n) => !CONNECTABLE.includes(n) && n !== "manual");
  $("#instrumentCards").innerHTML = (sim ? '<p class="muted">Dry run: every instrument is simulated. Switch Mode to Bench to set up the real ones.</p>' : "")
    + `<h3 class="sec">RS485 connections</h3>
    <p class="muted small">The bench has two RS485 buses, each on its own USB-RS485 converter and COM port: #1 to the IO card that switches the EV state (12 / 9 / 6 V), #2 to the energy meter.</p>
    <div class="cards">${cardsSection(bus, sim)}</div>`
    + `<h3 class="sec">Other connections</h3><div class="cards">${cardsSection(conn, sim)}</div>`
    + `<h3 class="sec">Bench actions</h3><p class="muted small">Done by you when the run prompts for them, until the EV emulator and IO board exist.</p>`
    + `<div class="cards">${cardsSection(bench, sim)}</div>`;
  $$("#instrumentCards .card").forEach(bindCard);
  if (!sim) AUTO_SCAN.filter((n) => !SCAN[n]).forEach((n) => scanInstrument(n, false));
}

/* ------------------------------------------------------------------ pre-run instrument setup */
function neededInstruments() {
  const need = new Set();
  for (const t of S.cat.tests) {
    const kids = S.cat.children[t.id] || [];
    const ticked = selected(t.id) || kids.some((k) => selected(k.id));
    if (!ticked) continue;
    (t.instruments || []).forEach((i) => need.add(i));
    const net = t.network || {};
    if (Object.keys(net).length) need.add("net");      // shows the Wi-Fi / SIM choice
    ((net[netMode()] || {}).instruments || []).forEach((i) => need.add(i));
  }
  return need;
}
function setupSkipped() { try { return localStorage.getItem("evac.skipSetup") === "1"; } catch (e) { return false; } }
function openSetup() {
  const need = neededInstruments();
  const conn = CONNECTABLE.filter((n) => need.has(n) && S.cat.instruments[n]);
  const manual = [...need].filter((n) => !CONNECTABLE.includes(n) && n !== "manual");
  $("#setupCards").innerHTML = conn.map((n) => cardHtml(n, false)).join("")
    || '<p class="muted">The ticked tests use no instrument with a connection to set up.</p>';
  $$("#setupCards .card").forEach(bindCard);
  $("#setupManual").textContent = manual.length
    ? "Prompted during the run (no connection to set up): " + manual.map((n) => INST_LABEL[n] || n).join(", ") + "." : "";
  $("#setupNoAsk").checked = setupSkipped();
  AUTO_SCAN.filter((n) => conn.includes(n)).forEach((n) => scanInstrument(n, false));
  $("#setupModal").hidden = false;
}
function closeSetup() {
  try { localStorage.setItem("evac.skipSetup", $("#setupNoAsk").checked ? "1" : "0"); } catch (e) { /* storage off */ }
  $("#setupModal").hidden = true;
  renderInstruments();   // keep the Instruments tab in step with what was edited here
  renderRunOpts();
}
$("#setupCancel").onclick = closeSetup;
$("#setupSkip").onclick = () => { closeSetup(); startRun(); };
$("#setupStart").onclick = () => { closeSetup(); startRun(); };
function renderRunOpts() {
  const run = S.profile.run || (S.profile.run = {});
  const sim = S.profile.sim || (S.profile.sim = {});
  const keys = Object.keys(S.cat.run_defaults).concat(["ocpp_during_run"]);
  $("#runOpts").innerHTML = keys.map((k) => `<span class="mono">${esc(k)}</span><input data-rk="${esc(k)}" value="${esc(JSON.stringify(run[k] ?? S.cat.run_defaults[k] ?? false))}">`).join("")
    + `<span class="mono">sim.time_scale</span><input data-sk="time_scale" value="${esc(JSON.stringify(sim.time_scale ?? 1000))}">`
    + `<span>Instrument setup</span><label><input type="checkbox" id="askSetup" ${setupSkipped() ? "" : "checked"}> ask to connect the instruments before every bench run</label>`;
  $("#askSetup").onchange = (e) => { try { localStorage.setItem("evac.skipSetup", e.target.checked ? "0" : "1"); } catch (err) { /* storage off */ } };
  $$("#runOpts [data-rk]").forEach((i) => i.onchange = () => { try { run[i.dataset.rk] = JSON.parse(i.value); i.classList.remove("bad"); } catch (e) { i.classList.add("bad"); } });
  $$("#runOpts [data-sk]").forEach((i) => i.onchange = () => { try { sim[i.dataset.sk] = JSON.parse(i.value); i.classList.remove("bad"); } catch (e) { i.classList.add("bad"); } });
}

/* ------------------------------------------------------------------ live run */
const PANES = { uart: "#paneUart", ble: "#paneBle", ocpp: "#paneOcpp", can: "#paneCan" };
const paneLines = { uart: [], ble: [], ocpp: [], can: [], log: [] };
function pushPane(kind, text) {
  const arr = paneLines[kind];
  arr.push(text);
  if (arr.length > 3000) arr.splice(0, 1000);
  schedulePaneRender(kind);
}
const paneDirty = new Set();
function schedulePaneRender(kind) {
  if (paneDirty.has(kind)) return;
  paneDirty.add(kind);
  requestAnimationFrame(() => {
    paneDirty.delete(kind);
    const el = kind === "log" ? $("#paneLog") : $(PANES[kind]);
    let lines = paneLines[kind];
    const f = kind === "uart" ? $("#uartFilter").value : kind === "ocpp" ? $("#ocppFilter").value : "";
    if (f) { let rx; try { rx = new RegExp(f, "i"); } catch (e) { rx = null; } lines = lines.filter((l) => (rx ? rx.test(l) : l.includes(f))); }
    const stick = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
    el.textContent = lines.slice(-600).join("\n");
    if (stick) el.scrollTop = el.scrollHeight;
  });
}
$("#uartFilter").oninput = () => schedulePaneRender("uart");
$("#ocppFilter").oninput = () => schedulePaneRender("ocpp");
const ts = (t) => new Date(t * 1000).toTimeString().slice(0, 8);

const PLOTS = { i: { series: [[], [], []], names: ["L1", "L2", "L3"] }, duty: { series: [[]] }, ntc: { series: [[]] }, p: { series: [[]] }, e: { series: [[]] } };
function addPoint(key, t, value) {
  const P = PLOTS[key];
  const vals = Array.isArray(value) ? value : [value];
  vals.forEach((v, i) => { if (typeof v === "number" && isFinite(v) && P.series[i]) { P.series[i].push([t, v]); if (P.series[i].length > 900) P.series[i].shift(); } });
  drawPlot(key);
}
function resetPlots() { Object.values(PLOTS).forEach((P) => P.series.forEach((s) => s.length = 0)); Object.keys(PLOTS).forEach(drawPlot); }
function cssVar(n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function resizePlots() { Object.keys(PLOTS).forEach(drawPlot); }
function drawPlot(key) {
  const c = $("#plot-" + key); if (!c) return;
  const dpr = window.devicePixelRatio || 1, w = c.clientWidth || 280, h = 150;
  if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  const P = PLOTS[key], all = P.series.flat();
  const ink2 = cssVar("--ink-2"), grid = cssVar("--grid"), axis = cssVar("--axis");
  const colors = [cssVar("--s1"), cssVar("--s2"), cssVar("--s3")];
  g.font = "10px system-ui"; g.fillStyle = ink2;
  if (!all.length) { g.fillText("no data yet", 8, h / 2); return; }
  let x0 = Math.min(...all.map((p) => p[0])), x1 = Math.max(...all.map((p) => p[0]));
  let y0 = Math.min(0, ...all.map((p) => p[1])), y1 = Math.max(...all.map((p) => p[1]));
  if (x1 === x0) x1 = x0 + 1; if (y1 === y0) y1 = y0 + 1;
  const L = 40, R = 6, T = 6, B = 18, pw = w - L - R, ph = h - T - B;
  const X = (v) => L + (v - x0) / (x1 - x0) * pw, Y = (v) => T + ph - (v - y0) / (y1 - y0) * ph;
  for (let i = 0; i <= 4; i++) {
    const v = y0 + (y1 - y0) * i / 4, y = Y(v);
    g.strokeStyle = grid; g.lineWidth = 1; g.beginPath(); g.moveTo(L, y); g.lineTo(w - R, y); g.stroke();
    g.fillText(v.toPrecision(3), 2, y + 3);
  }
  g.strokeStyle = axis; g.beginPath(); g.moveTo(L, T + ph); g.lineTo(w - R, T + ph); g.stroke();
  g.fillText(x0.toFixed(0) + " s", L, h - 4); g.fillText(x1.toFixed(0) + " s", w - R - 40, h - 4);
  P.series.forEach((s, i) => {
    if (!s.length) return;
    g.strokeStyle = colors[i % 3]; g.lineWidth = 2; g.lineJoin = "round"; g.beginPath();
    s.forEach((p, j) => (j ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1])))); g.stroke();
  });
  if (key === "i") {
    const used = P.series.map((s, i) => [s, i]).filter(([s]) => s.length);
    $("#lg-i").innerHTML = used.length > 1 ? used.map(([, i]) => `<span><i style="background:${colors[i]}"></i>${P.names[i]}</span>`).join("") : "";
  }
  c.onmousemove = (ev) => {
    const r = c.getBoundingClientRect(), tx = x0 + (ev.clientX - r.left - L) / pw * (x1 - x0);
    const near = P.series.map((s) => s.length ? s.reduce((a, b) => (Math.abs(b[0] - tx) < Math.abs(a[0] - tx) ? b : a)) : null);
    c.title = near.map((p, i) => (p ? `${P.names ? P.names[i] + " " : ""}${p[1].toPrecision(4)} @ ${p[0].toFixed(1)} s` : "")).filter(Boolean).join("\n");
  };
}
window.addEventListener("resize", resizePlots);

let plotT0 = null;
function onEvent(ev) {
  const d = ev.data;
  switch (ev.ch) {
    case "uart": if (d.text) pushPane("uart", `${ts(ev.t)} ${d.text}`); else if (d.event) pushPane("uart", `${ts(ev.t)} [${d.event}] ${d.error || ""}`); break;
    case "ble": pushPane("ble", `${ts(ev.t)} ${d.dir || ""} ${d.text || d.hex || ""}`); break;
    case "ocpp": {
      if (d.event) { pushPane("ocpp", `${ts(ev.t)} -- ${d.event} ${d.cp || ""}`); break; }
      const arrow = d.dir === "in" ? "<-" : "->";
      const kind = { 2: "CALL", 3: "RESULT", 4: "ERROR" }[d.type] || "RAW";
      pushPane("ocpp", `${ts(ev.t)} ${arrow} ${kind} ${d.action || ""} ${JSON.stringify(d.payload ?? d.raw ?? "").slice(0, 300)}`);
      break;
    }
    case "can": pushPane("can", `${ts(ev.t)} ${d.src || ""} ${JSON.stringify(d)}`); break;
    case "step":
      if (d.step) { $("#curStep").textContent = d.step; pushPane("log", `${ts(ev.t)} ${d.test}  ${d.section === "cleanup" ? "[cleanup] " : ""}${d.step}`); }
      break;
    case "run":
      if (d.event === "test_start") { $("#curTest").textContent = `${d.id} ${d.name} (${d.level})`; resetPlots(); plotT0 = null; $("#plotTest").textContent = d.id; }
      if (d.event === "run_start") { pushPane("log", `${ts(ev.t)} RUN START ${d.dir} (${d.tests} tests${d.simulated ? ", SIMULATED" : ""})`); }
      if (d.event === "run_end") { pushPane("log", `${ts(ev.t)} RUN END ${d.status}`); $("#curTest").textContent = "-"; loadRuns(); }
      break;
    case "result": {
      pushPane("log", `${ts(ev.t)} ==> ${d.id}${d.trigger ? " @" + d.trigger : ""} ${d.verdict}${d.reason ? "  " + d.reason : ""}`);
      const g = d.diagnosis || {};
      if (g.nature) pushPane("log", `      Nature of error: ${g.nature}`);
      if (g.cause) pushPane("log", `      Possible cause: ${g.cause}`);
      if (g.fix) pushPane("log", `      Required rectification: ${g.fix}`);
      for (const o of d.observations || []) pushPane("log", `      Observation: ${o.nature} | cause: ${o.cause} | fix: ${o.fix}`);
      break;
    }
    case "plot": {
      const t = d.t ?? 0;
      if (d.i_ph !== undefined && d.i_ph !== null) addPoint("i", t, d.i_ph);
      else if (d.i_measured !== undefined && d.i_measured !== null) addPoint("i", t, d.i_measured);
      if (d.duty != null) addPoint("duty", t, d.duty);
      if (d.ntc != null) addPoint("ntc", t, d.ntc);
      if (d.p != null) addPoint("p", t, d.p);
      if (d.e != null) addPoint("e", t, d.e);
      break;
    }
    case "prompt": if (d.event === "open") showPrompt(d); else if (d.event === "close") closePrompt(d.id); break;
    case "alert": alertBox(d.text, d.level === "danger" ? "danger" : "warning"); break;
    default: break;
  }
}
function connectStream() {
  const es = new EventSource("/api/stream?since=" + S.seq);
  es.onmessage = (m) => { try { const evs = JSON.parse(m.data); evs.forEach((e) => { S.seq = Math.max(S.seq, e.seq); onEvent(e); }); } catch (e) { /* ignore a bad frame */ } };
  es.onerror = () => { es.close(); setTimeout(connectStream, 2000); };
}
async function pollStatus() {
  let st; try { st = await api("/api/run/status"); } catch (e) { return; }
  const b = $("#runBadge");
  b.textContent = st.status + (st.simulated ? " · SIMULATED" : "") + (st.paused ? " · paused" : "");
  b.className = "pill " + (st.busy ? "running" : "") + (st.simulated ? " sim" : "");
  $("#counts").innerHTML = Object.entries(st.counts || {}).map(([v, n]) => `${badge(v)} ${n}`).join(" ");
  const done = Object.values(st.counts || {}).reduce((a, b) => a + b, 0);
  $("#progressBar").style.width = st.planned ? Math.min(100, done / Math.max(st.planned, 1) * 100) + "%" : "0";
  if (st.current) $("#curTest").textContent = $("#curTest").textContent === "-" ? st.current : $("#curTest").textContent;
  for (const p of st.prompts || []) if (!PROMPT.cur || PROMPT.cur.id !== p.id) showPrompt(p);
  $("#btnStart").disabled = st.busy;
}
$("#btnPause").onclick = () => api("/api/run/pause", { method: "POST" }).catch((e) => alertBox(e.message));
$("#btnResume").onclick = () => api("/api/run/resume", { method: "POST" }).catch((e) => alertBox(e.message));
$("#btnStop").onclick = () => { if (confirm("Stop the run? The current test is cleaned up and the rest are NOT RUN.")) api("/api/run/stop", { method: "POST" }).catch((e) => alertBox(e.message)); };

/* ------------------------------------------------------------------ prompts */
const PROMPT = { cur: null, timer: null };
function showPrompt(p) {
  PROMPT.cur = p;
  $("#promptTest").textContent = p.test_id ? `${p.test_id} - ${{ prompt: "engineer action", enter: "enter a reading", enter_table: "enter readings", confirm: "confirm", choose: "choose" }[p.kind] || p.kind}` : "";
  $("#promptText").textContent = p.text;
  const f = $("#promptFields");
  if (p.kind === "enter") f.innerHTML = `<label>${esc(p.fields[0] || "value")} (${esc(p.unit)}) <input id="pv" type="number" step="any" autofocus></label>`;
  else if (p.kind === "enter_table") f.innerHTML = p.fields.map((n) => `<label>${esc(n)} (${esc(p.unit)}) <input data-n="${esc(n)}" type="number" step="any"></label>`).join("");
  else if (p.kind === "choose") f.innerHTML = `<select id="pv">${p.options.map((o) => `<option>${esc(o)}</option>`).join("")}</select>`;
  else f.innerHTML = "";
  $('[data-act="no"]').hidden = p.kind !== "confirm";
  $('[data-act="done"]').textContent = p.kind === "confirm" ? "Yes" : "Done";
  $("#promptModal").hidden = false;
  const end = Date.now() + (p.timeout_s || 600) * 1000;
  clearInterval(PROMPT.timer);
  PROMPT.timer = setInterval(() => { const s = Math.max(0, Math.round((end - Date.now()) / 1000)); $("#promptTimer").textContent = `times out in ${s} s`; }, 500);
  setTimeout(() => { const i = $("#promptFields input"); if (i) i.focus(); }, 50);
}
function closePrompt(id) { if (!PROMPT.cur || (id && PROMPT.cur.id !== id)) return; PROMPT.cur = null; clearInterval(PROMPT.timer); $("#promptModal").hidden = true; }
$("#btnAbortRun").onclick = async () => {
  if (!confirm("Abort the whole run? This test is cleaned up and every remaining test is NOT RUN.")) return;
  const p = PROMPT.cur;
  try { await api("/api/run/stop", { method: "POST" }); alertBox("Run aborted", "warning"); } catch (e) { alertBox(e.message, "danger"); }
  closePrompt(p && p.id);
};
$$("#promptModal [data-act]").forEach((b) => b.onclick = async () => {
  const p = PROMPT.cur; if (!p) return;
  const act = b.dataset.act;
  const ans = { action: act === "done" && p.kind === "confirm" ? "yes" : act };
  if (act === "done") {
    if (p.kind === "enter") { const v = parseFloat($("#pv").value); if (!isFinite(v)) { $("#pv").classList.add("bad"); return; } ans.value = v; }
    if (p.kind === "enter_table") {
      ans.values = {}; let bad = false;
      $$("#promptFields input").forEach((i) => { const v = parseFloat(i.value); if (!isFinite(v)) { i.classList.add("bad"); bad = true; } ans.values[i.dataset.n] = v; });
      if (bad) return;
    }
    if (p.kind === "choose") ans.value = $("#pv").value;
  }
  try { await api("/api/prompt/" + p.id, { method: "POST", body: ans }); } catch (e) { alertBox(e.message); }
  closePrompt(p.id);
});

/* ------------------------------------------------------------------ results */
async function loadRuns() {
  let r; try { r = await api("/api/runs"); } catch (e) { return; }
  $("#dataRootNote").textContent = r.data_root ? `in ${r.data_root}\\EVAC` : "(no Rootline data folder set: set it in the portal under Settings)";
  $("#runTable tbody").innerHTML = r.runs.map((x) => `<tr><td class="mono small">${esc(x.dir)}</td><td>${esc(x.variant)}</td><td>${esc(x.serial)}</td>
    <td>${esc(x.mode)}</td><td>${esc(x.status)}</td><td>${Object.entries(x.counts).map(([v, n]) => `${badge(v)} ${n}`).join(" ")}</td>
    <td><button class="btn small" data-run="${esc(x.dir)}">Open</button></td></tr>`).join("") || `<tr><td colspan="7" class="muted">No runs yet</td></tr>`;
  $$("[data-run]").forEach((b) => b.onclick = () => openRun(b.dataset.run));
}
$("#btnRefreshRuns").onclick = loadRuns;
$("#btnOpenRunFolder").onclick = async () => {
  try { await api("/api/run/open-folder", { method: "POST", body: { dir: S.runSel } }); } catch (e) { alertBox(e.message); }
};
async function openRun(dir) {
  S.runSel = dir;
  const r = await api(`/api/runs/${dir}/results`);
  S.results = r.results;
  $("#runDetail").hidden = false;
  $("#runTitle").textContent = `${dir} · ${r.state.status || ""}`;
  const f = (n) => r.files.includes(n) ? `<a href="/files/${dir}/${n}" target="_blank">${n}</a>` : "";
  $("#reportLinks").innerHTML = ["report.html", "report.pdf", "results.csv", "uart.log", "ble.log", "ocpp.jsonl", "rms.jsonl", "sync.json", "can.log", "events.jsonl"].map(f).join("");
  $("#btnResumeRun").hidden = !["running", "prepared", "retesting"].includes(r.state.status);
  renderResults();
}
function diagHtml(x) {
  const g = x.diagnosis || {};
  const parts = [];
  if (g.nature) {
    parts.push(`<div class="diag"><b>Nature of error:</b> ${esc(g.nature)}</div>`);
    if (g.cause) parts.push(`<div class="diag"><b>Possible cause:</b> ${esc(g.cause)}</div>`);
    if (g.fix) parts.push(`<div class="diag"><b>Required rectification:</b> ${esc(g.fix)}</div>`);
  } else if (x.reason) parts.push(esc(x.reason));
  for (const o of x.observations || [])
    parts.push(`<div class="diag obs"><b>Observation:</b> ${esc(o.nature)}<br><b>Possible cause:</b> ${esc(o.cause)}<br><b>Required rectification:</b> ${esc(o.fix)}</div>`);
  return parts.join("");
}
function renderResults() {
  const vf = $("#verdictFilter").value;
  $("#resultTable tbody").innerHTML = S.results.filter((x) => !vf || x.verdict === vf).map((x) => `<tr>
    <td><input type="checkbox" data-rid="${esc(x.id)}"></td><td>${esc(x.id)}${x.trigger ? ` <span class="muted small">@${esc(x.trigger)}</span>` : ""}</td>
    <td>${esc(x.name)}</td><td class="lvl">${esc(x.level)}</td><td>${badge(x.verdict)}</td><td>${x.attempt}${x.retest ? " (retest)" : ""}</td>
    <td class="small">${diagHtml(x)}</td></tr>`).join("");
}
$("#verdictFilter").onchange = renderResults;
async function retest(mode) {
  const ids = $$("#resultTable [data-rid]:checked").map((c) => c.dataset.rid);
  if (mode === "selected" && !ids.length) return alertBox("Tick the tests to retest");
  try { await api("/api/retest", { method: "POST", body: { dir: S.runSel, mode, ids } }); alertBox("Retest started", "ok"); $$(".tab").find((t) => t.dataset.page === "run").click(); }
  catch (e) { alertBox(e.message, "danger"); }
}
$("#btnRetestFailed").onclick = () => retest("failed");
$("#btnRetestAll").onclick = () => retest("all");
$("#btnRetestSel").onclick = () => retest("selected");
$("#btnResumeRun").onclick = async () => { try { await api("/api/runs/resume", { method: "POST", body: { dir: S.runSel } }); $$(".tab").find((t) => t.dataset.page === "run").click(); } catch (e) { alertBox(e.message, "danger"); } };

init().catch((e) => alertBox("Could not start the UI: " + e.message, "danger"));
