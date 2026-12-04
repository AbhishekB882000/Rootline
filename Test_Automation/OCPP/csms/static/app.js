"use strict";
// Everything a charger sends is untrusted, so it only ever reaches the page as text
// (el() and textContent), never as HTML.

const POLL_MS = 1000;
const MAX_ROWS = 1500;
const $ = (id) => document.getElementById(id);

let selectedId = null;
let selectedVersion = null;
let settings = null;
let activeTab = "overview";
let lastFrameSeq = 0;
let lastStationJson = "";
let lastConfigJson = "";
let frames = [];
let stationNow = null;
let expanded = new Set();
let currentCommand = null;
let currentSchema = null;
let currentForm = null;
let commandMode = "form";
let commandNames = [];
let polling = false;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  return response.json();
}

let toastTimer = null;
function toast(text) {
  const box = $("toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

function stationPath(suffix = "") {
  return `/api/stations/${encodeURIComponent(selectedId)}${suffix}`;
}

function localTime(iso, withMs = false) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso || "";
  const time = date.toLocaleTimeString([], { hour12: false });
  return withMs ? `${time}.${String(date.getMilliseconds()).padStart(3, "0")}` : time;
}

function localDateTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString([], { hour12: false });
}

// Polling

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const overview = await api("/api/overview");
    setLink(true);
    renderOverview(overview);
    await pollNetwork();
    if (selectedId) await refreshStation();
  } catch (error) {
    setLink(false);
  } finally {
    polling = false;
  }
}

function setLink(ok) {
  const badge = $("link-status");
  badge.textContent = ok ? "CSMS running" : "CSMS not responding";
  badge.className = `badge ${ok ? "healthy" : "critical"}`;
}

// The PC can be on several networks at once (Wi-Fi, Ethernet, its own hotspot). The
// charger needs the address on the network it is on, so each one can be picked.
const HOST_KEY = "csms.chargerHost";
const HOTSPOT_PREFIX = "192.168.137."; // Windows Mobile Hotspot always uses this range

function hostLabel(address) {
  return address.startsWith(HOTSPOT_PREFIX) ? `${address} (this PC's hotspot)` : address;
}

function savedHost() {
  try {
    return localStorage.getItem(HOST_KEY);
  } catch {
    return null;
  }
}

function pickHost(addresses) {
  const select = $("charger-host");
  const shown = [...select.options].map((option) => option.value);
  if (shown.join() !== addresses.join()) {
    // Rebuilt only when the PC's networks change, so an open list isn't disturbed.
    const previous = select.value;
    select.replaceChildren(
      ...addresses.map((address) => new Option(hostLabel(address), address)),
    );
    const wanted = [previous, savedHost()].find((a) => addresses.includes(a));
    if (wanted) select.value = wanted;
  }
  select.hidden = addresses.length < 2;
  return select.value || addresses[0];
}

function renderOverview(overview) {
  const { server, stations, refused } = overview;
  const host = pickHost(server.addresses) || "<this PC's address>";
  const base = `ws://${host}:${server.port}/`;
  $("charger-url").textContent = `${base}<ChargePointId>`;
  $("copy-url").dataset.url = base;
  $("example-url").textContent = `${base}CP001`;
  $("restart-banner").hidden = !server.restart_needed;
  $("restart-banner").textContent = "The port setting has changed. Restart the CSMS to use it. "
    + `Charge points still connect on port ${server.port}.`;
  renderPublic(overview.public);

  $("no-stations").hidden = stations.length > 0;
  $("station-list").replaceChildren(...stations.map(stationItem));
  $("refused-box").hidden = refused.length === 0;
  $("refused-list").replaceChildren(...refused.slice(0, 10).map((item) => el("li", {},
    el("strong", { text: item.reason }),
    el("div", { text: `${localTime(item.t)} from ${item.remote}, path ${item.path}` }))));

  if (selectedId && !stations.some((s) => s.id === selectedId)) selectStation(null);
  if (!selectedId && !showingNetwork && stations.length === 1) selectStation(stations[0].id);
  $("welcome").hidden = stations.length > 0 || showingNetwork;
}

// Network log: relay, TCP and HTTP handshake events (csms/tunnel.py, LoggedProtocol)

const MAX_NET_ROWS = 2000;
let showingNetwork = false;
let netEvents = [];
let lastNetSeq = 0;
let netUnseen = 0;

async function pollNetwork() {
  const fresh = await api(`/api/network?since=${lastNetSeq}`);
  if (!fresh.length) return;
  lastNetSeq = fresh[fresh.length - 1].seq;
  netEvents.push(...fresh);
  if (netEvents.length > MAX_NET_ROWS) netEvents = netEvents.slice(-MAX_NET_ROWS);
  if (showingNetwork) {
    renderNetwork();
  } else {
    netUnseen += fresh.filter((event) => event.level === "problem").length;
    renderNetUnseen();
  }
}

function renderNetUnseen() {
  $("net-unseen").hidden = !netUnseen;
  $("net-unseen").textContent = netUnseen;
}

function showNetwork(on) {
  showingNetwork = on;
  $("open-network").classList.toggle("selected", on);
  $("network").hidden = !on;
  if (on) {
    selectStation(null);
    $("welcome").hidden = true;
    netUnseen = 0;
    renderNetUnseen();
    renderNetwork();
  }
}

function renderNetwork() {
  const filter = $("net-filter").value.trim().toLowerCase();
  const problemsOnly = $("net-problems-only").checked;
  const visible = netEvents.filter((event) => (!problemsOnly || event.level === "problem")
    && (!filter || `${event.where} ${event.text}`.toLowerCase().includes(filter))).reverse();
  const wrap = $("net-wrap");
  const keep = wrap.scrollTop;
  $("net-rows").replaceChildren(...visible.map((event) => el("tr", { class: event.level },
    el("td", { class: "time", text: localTime(event.t, true) }),
    el("td", { class: `where ${event.where}`, text: event.where }),
    el("td", {}, event.level === "problem"
      ? el("span", { class: "problem-text", text: event.text }) : event.text))));
  wrap.scrollTop = keep;
  $("no-net").hidden = visible.length > 0;
  $("no-net").textContent = netEvents.length ? "Nothing matches the filter" : "Nothing yet";
  $("net-test").hidden = !publicStatus || publicStatus.state !== "on";
}

async function testPublic() {
  const button = $("net-test");
  button.disabled = true;
  button.textContent = "Testing...";
  try {
    const result = await api("/api/public/test", {});
    toast(result.text);
  } catch (error) {
    toast("Could not reach the CSMS");
  }
  button.disabled = false;
  button.textContent = "Test public address";
  pollNetwork();
}

// Public address (charger on a SIM): see csms/tunnel.py

let publicStatus = null;

const PUBLIC_BADGES = {
  starting: ["info", "Opening"],
  on: ["healthy", "Open"],
  retrying: ["warning", "Reconnecting"],
};

function renderPublic(pub) {
  publicStatus = pub;
  $("net-test").hidden = !pub || pub.state !== "on";
  $("public-info").hidden = !pub;
  if (!pub) return;
  const running = pub.state !== "off";
  const base = pub.port ? `ws://${pub.host}:${pub.port}/` : null;
  $("public-url").hidden = !running || !base;
  $("copy-public").hidden = !running || !base;
  if (base) {
    $("public-url").textContent = `${base}<ChargePointId>`;
    $("copy-public").dataset.url = base;
  }
  const badge = PUBLIC_BADGES[pub.state];
  $("public-state").hidden = !badge;
  if (badge) {
    $("public-state").className = `badge ${badge[0]}`;
    $("public-state").textContent = badge[1];
    $("public-state").title = `${pub.connections} connected now, ${pub.total_connections} since it opened`;
  }
  $("public-toggle").textContent = running ? "Stop public address" : "Open public address";

  const banner = $("public-banner");
  let text = "";
  let tone = "info";
  if (pub.state === "retrying" || (pub.state === "starting" && pub.error)) {
    text = `Public address: ${pub.error}`;
    tone = "warning";
  } else if (pub.state === "on") {
    const who = pub.allowed_ids.length
      ? `Only ${pub.allowed_ids.join(", ")} can connect this way.`
      : "Any charge point ID can connect this way: set the allowed IDs to limit it.";
    text = `Public address open. On the charger enter host ${pub.host} and port ${pub.port}, `
      + `with the charger's ID as the path, using ws:// (not wss://). ${who} `
      + "If the charger doesn't appear, open the Network log on the left.";
    if (pub.note) text = `${pub.note} ${text}`;
    tone = pub.allowed_ids.length && !pub.note ? "info" : "warning";
  }
  banner.hidden = !text;
  banner.textContent = text;
  banner.className = `banner${tone === "info" ? " info" : ""}`;
}

function openPublicDialog() {
  const ids = publicStatus ? publicStatus.allowed_ids : [];
  $("public-ids").value = ids.join(", ");
  $("public-error").hidden = true;
  $("public-dialog").showModal();
}

async function setPublic(on, ids) {
  const body = ids === undefined ? { on } : { on, ids };
  const result = await api("/api/public", body);
  if (!result.ok) return result.error || "Failed";
  renderPublic(result.public);
  return null;
}

async function startPublic() {
  const ids = $("public-ids").value.split(/[\s,;]+/).filter(Boolean);
  const error = await setPublic(true, ids);
  if (error) {
    $("public-error").textContent = error;
    $("public-error").hidden = false;
    return;
  }
  $("public-dialog").close();
  toast("Opening the public address. It appears at the top in a few seconds.");
}

async function togglePublic() {
  if (!publicStatus || publicStatus.state === "off") {
    openPublicDialog();
    return;
  }
  const error = await setPublic(false);
  toast(error || "Public address stopped. Chargers on your own network are not affected.");
}

function stationItem(station) {
  const model = station.boot ? `${station.boot.vendor} ${station.boot.model}` : "No BootNotification yet";
  const problems = station.problem_count
    ? el("span", { class: "count", text: station.problem_count, title: "Problems found" }) : null;
  const sub = station.connected
    ? `OCPP ${station.version}, ${station.remote}`
    : `Disconnected, OCPP ${station.version}`;
  return el("li", {}, el("button", {
    class: `station${station.id === selectedId ? " selected" : ""}`,
    type: "button",
    onclick: () => selectStation(station.id),
  },
  el("span", { class: "station-name" },
    el("span", {}, el("span", { class: `dot${station.connected ? " on" : ""}` }), station.id), problems),
  el("div", { class: "station-sub", text: model }),
  el("div", { class: "station-sub", text: sub })));
}

function selectStation(id) {
  if (id && showingNetwork) showNetwork(false);
  selectedId = id;
  selectedVersion = null;
  stationNow = null;
  frames = [];
  expanded = new Set();
  lastFrameSeq = 0;
  lastStationJson = "";
  lastConfigJson = "";
  $("message-rows").replaceChildren();
  $("detail").hidden = !id;
  if (id) poll();
}

async function refreshStation() {
  const id = selectedId;
  const station = await api(stationPath());
  if (id !== selectedId || station.ok === false) return;
  if (station.version !== selectedVersion) {
    selectedVersion = station.version;
    await loadCatalog();
  }
  const json = JSON.stringify(station);
  if (json !== lastStationJson) {
    lastStationJson = json;
    stationNow = station;
    renderStation(station);
    renderConfig(station);
  }
  const fresh = await api(stationPath(`/frames?since=${lastFrameSeq}`));
  if (id === selectedId && fresh.length) {
    lastFrameSeq = fresh[fresh.length - 1].seq;
    frames.push(...fresh);
    if (frames.length > MAX_ROWS) frames = frames.slice(-MAX_ROWS);
    renderMessages();
  }
}

// Overview

function renderStation(station) {
  $("detail-id").textContent = station.id;
  $("detail-sub").textContent = station.connected
    ? `OCPP ${station.version}, connected from ${station.remote} since ${localDateTime(station.connected_at)}`
    : `Disconnected ${localDateTime(station.disconnected_at)}: ${station.close_reason || "unknown"}`;
  const state = $("detail-state");
  state.textContent = station.connected ? "Connected" : "Disconnected";
  state.className = `badge ${station.connected ? "healthy" : "critical"}`;
  $("forget").hidden = station.connected;

  const count = $("problem-count");
  count.hidden = !station.problem_count;
  count.textContent = station.problem_count;

  const boot = station.boot || {};
  const facts = [
    ["Vendor", boot.vendor], ["Model", boot.model], ["Serial number", boot.serial],
    ["Firmware", boot.firmware], ["Boot reason", boot.boot_reason],
    ["Boot answer", station.boot_status], ["Meter type", boot.meter_type],
    ["Meter serial", boot.meter_serial], ["ICCID", boot.iccid], ["IMSI", boot.imsi],
    ["Basic auth user", station.basic_user],
    ["Last message", localDateTime(station.last_seen)],
    ["Last heartbeat", localDateTime(station.last_heartbeat)],
    ["Messages", station.message_count],
  ].filter(([, value]) => value !== null && value !== undefined && value !== "");
  $("facts").replaceChildren(...facts.map(([name, value]) => el("div", {},
    el("dt", { text: name }), el("dd", { text: value }))));

  renderConnectors(station);
  renderTransactions(station);
  updateQuickActions();
}

function statusTone(status) {
  if (["Available", "Charging", "Finishing"].includes(status)) return "healthy";
  if (["Preparing", "Occupied", "Reserved", "SuspendedEV", "SuspendedEVSE"].includes(status)) return "info";
  if (status === "Unavailable") return "warning";
  if (status === "Faulted") return "critical";
  return "";
}

function renderConnectors(station) {
  const cards = new Map();
  for (const [key, connector] of Object.entries(station.connectors)) cards.set(key, connector);
  // Meter values can arrive before any status, or for an EVSE with several connectors.
  const shown = new Set(Object.values(station.connectors).map((c) => String(c.evse)));
  for (const evse of Object.keys(station.meters)) {
    if (!shown.has(evse)) cards.set(evse, { evse: Number(evse), connector: null, status: null });
  }
  const seen = new Set();
  const nodes = [...cards.entries()]
    .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
    .map(([, connector]) => {
      const first = !seen.has(String(connector.evse));
      seen.add(String(connector.evse));
      return connectorCard(station, connector, first);
    });
  $("connectors").replaceChildren(...nodes);
  $("no-connectors").hidden = nodes.length > 0;
}

function connectorTitle(connector, version) {
  if (version === "1.6") return connector.evse === 0 ? "Whole charger (connector 0)" : `Connector ${connector.evse}`;
  if (connector.evse === 0) return "Whole station (EVSE 0)";
  return connector.connector === null ? `EVSE ${connector.evse}` : `EVSE ${connector.evse}, connector ${connector.connector}`;
}

function connectorCard(station, connector, showMeters) {
  const active = station.transactions.find((t) => t.active && t.evse === connector.evse);
  const hasError = connector.error_code && connector.error_code !== "NoError";
  const errorText = hasError ? [connector.error_code, connector.vendor_error_code, connector.info].filter(Boolean).join(", ") : "";
  const card = el("div", { class: "connector" },
    el("div", { class: "connector-head" },
      el("span", { text: connectorTitle(connector, station.version) }),
      connector.status ? el("span", { class: `badge ${statusTone(connector.status)}`, text: connector.status }) : null),
    hasError ? el("p", { class: "connector-error", text: errorText }) : null,
    active ? el("p", { class: "connector-tx", text: `Transaction ${active.id}, tag ${active.id_tag || "unknown"}, ${formatEnergy(active)}` }) : null);

  const meters = showMeters ? Object.values(station.meters[connector.evse] || {}) : [];
  if (meters.length) {
    meters.sort((a, b) => `${a.measurand}${a.phase}`.localeCompare(`${b.measurand}${b.phase}`));
    card.append(el("table", { class: "meter-table" }, el("tbody", {}, ...meters.map((meter) => el("tr", {},
      el("td", { text: [meter.measurand, meter.phase, meter.location].filter(Boolean).join(" ") }),
      el("td", { text: `${meter.value}${meter.multiplier ? ` x10^${meter.multiplier}` : ""} ${meter.unit || ""}` }))))));
  }
  if (station.connected && connector.evse !== 0) card.append(connectorButtons(station, connector, active));
  return card;
}

function connectorButtons(station, connector, active) {
  const v16 = station.version === "1.6";
  const tag = () => (settings ? settings.values.default_id_tag : "TEST-TAG");
  const start = () => (v16
    ? ["RemoteStartTransaction", { connectorId: connector.evse, idTag: tag() }]
    : ["RequestStartTransaction", {
      evseId: connector.evse,
      remoteStartId: Math.floor(Date.now() / 1000),
      idToken: { idToken: tag(), type: "Central" },
    }]);
  const stop = () => (v16
    ? ["RemoteStopTransaction", { transactionId: active.id }]
    : ["RequestStopTransaction", { transactionId: active.id }]);
  const unlock = () => (v16
    ? ["UnlockConnector", { connectorId: connector.evse }]
    : ["UnlockConnector", { evseId: connector.evse, connectorId: connector.connector ?? 1 }]);
  return el("div", { class: "toolbar" },
    active
      ? quickButton("Remote stop", stop)
      : quickButton("Remote start", start),
    quickButton("Unlock", unlock));
}

function quickButton(label, build) {
  const button = el("button", {
    class: "btn btn-secondary btn-small",
    type: "button",
    text: label,
    onclick: async () => {
      button.disabled = true;
      const [action, payload] = build();
      try {
        const result = await api(stationPath("/commands"), { action, payload });
        toast(`${action}: ${describeResult(result)}`);
      } catch (error) {
        toast(`${action}: could not reach the CSMS`);
      }
      button.disabled = false;
    },
  });
  return button;
}

// The charger's verdict. SetVariables answers per variable, not with a single status.
function answerStatus(payload) {
  if (!payload) return undefined;
  const variables = payload.setVariableResult;
  if (Array.isArray(variables) && variables.length) return variables[0].attributeStatus;
  return payload.status;
}

function describeResult(result) {
  if (result.outcome === "result") {
    return `${answerStatus(result.payload) || "Answered"} in ${result.latency_ms} ms`;
  }
  return result.error || "Failed";
}

function formatEnergy(transaction) {
  const { meter_start: start, meter_last: last } = transaction;
  if (start === null || last === null || start === undefined || last === undefined) return "energy unknown";
  return `${((last - start) / 1000).toFixed(3)} kWh`;
}

function renderTransactions(station) {
  $("no-transactions").hidden = station.transactions.length > 0;
  $("transactions").replaceChildren(...station.transactions.map((t) => el("tr", {},
    el("td", { text: t.id }),
    el("td", { text: t.evse ?? "" }),
    el("td", { text: t.id_tag || "" }),
    el("td", { text: localDateTime(t.started) }),
    el("td", { text: t.active ? "In progress" : localDateTime(t.stopped) }),
    el("td", { text: formatEnergy(t) }),
    el("td", { text: t.reason || "" }))));
}

// Commands

async function loadCatalog() {
  commandNames = await api(`/api/catalog/${encodeURIComponent(selectedVersion)}`);
  currentCommand = null;
  $("command-title").textContent = "Choose a command";
  $("command-form").replaceChildren();
  $("command-json").hidden = true;
  $("command-mode").hidden = true;
  $("command-actions").hidden = true;
  $("command-result").replaceChildren();
  showQuickResult("", "");
  renderCommandList();
}

// Sections of the Commands tab: [command, label]. A command of the catalog that is missing
// here still gets a button, under "Other".
const COMMAND_GROUPS = [
  ["Charging", [
    ["RemoteStartTransaction", "Start charging"],
    ["RemoteStopTransaction", "Stop charging"],
    ["RequestStartTransaction", "Start charging"],
    ["RequestStopTransaction", "Stop charging"],
    ["GetTransactionStatus", "Transaction status"],
    ["CostUpdated", "Send cost"],
  ]],
  ["Connector and reservation", [
    ["UnlockConnector", "Unlock connector"],
    ["ChangeAvailability", "Change availability"],
    ["ReserveNow", "Reserve"],
    ["CancelReservation", "Cancel reservation"],
  ]],
  ["Charger control", [
    ["Reset", "Reset"],
    ["TriggerMessage", "Request a message"],
    ["ExtendedTriggerMessage", "Request a message (security)"],
    ["DataTransfer", "Vendor data"],
  ]],
  ["Configuration", [
    ["GetConfiguration", "Read configuration"],
    ["ChangeConfiguration", "Change configuration"],
    ["GetVariables", "Read variables"],
    ["SetVariables", "Change variables"],
    ["GetBaseReport", "Full report"],
    ["GetReport", "Custom report"],
    ["SetNetworkProfile", "Network profile"],
  ]],
  ["Smart charging", [
    ["SetChargingProfile", "Set charging profile"],
    ["GetChargingProfiles", "Read charging profiles"],
    ["ClearChargingProfile", "Clear charging profile"],
    ["GetCompositeSchedule", "Read schedule"],
  ]],
  ["Tags and local list", [
    ["SendLocalList", "Send local list"],
    ["GetLocalListVersion", "Local list version"],
    ["ClearCache", "Clear tag cache"],
    ["CustomerInformation", "Customer information"],
  ]],
  ["Firmware and logs", [
    ["UpdateFirmware", "Update firmware"],
    ["SignedUpdateFirmware", "Update firmware (signed)"],
    ["PublishFirmware", "Publish firmware"],
    ["UnpublishFirmware", "Unpublish firmware"],
    ["GetDiagnostics", "Upload diagnostics"],
    ["GetLog", "Upload log"],
  ]],
  ["Certificates", [
    ["InstallCertificate", "Install certificate"],
    ["GetInstalledCertificateIds", "List certificates"],
    ["DeleteCertificate", "Delete certificate"],
    ["CertificateSigned", "Send signed certificate"],
  ]],
  ["Monitoring", [
    ["SetVariableMonitoring", "Set monitor"],
    ["ClearVariableMonitoring", "Clear monitor"],
    ["GetMonitoringReport", "Monitoring report"],
    ["SetMonitoringBase", "Monitoring base"],
    ["SetMonitoringLevel", "Monitoring level"],
  ]],
  ["Display messages", [
    ["SetDisplayMessage", "Show message"],
    ["GetDisplayMessages", "Read messages"],
    ["ClearDisplayMessage", "Clear message"],
  ]],
];

function commandSections() {
  const grouped = new Set(COMMAND_GROUPS.flatMap(([, items]) => items.map(([name]) => name)));
  const other = commandNames.filter((name) => !grouped.has(name)).map((name) => [name, name]);
  return [...COMMAND_GROUPS, ["Other", other]]
    .map(([title, items]) => [title, items.filter(([name]) => commandNames.includes(name))]);
}

function renderCommandList() {
  const filter = $("command-filter").value.trim().toLowerCase();
  const sections = commandSections()
    .map(([title, items]) => [title, items.filter((item) => [title, ...item].some((text) => text.toLowerCase().includes(filter)))])
    .filter(([, items]) => items.length);
  $("command-list").replaceChildren(...sections.map(([title, items]) => el("li", { class: "command-group" },
    el("h3", { text: title }),
    el("div", { class: "command-buttons" }, ...items.map(([name, label]) => commandButton(name, label))))));
  if (!sections.length) $("command-list").append(el("li", { class: "empty", text: "No command matches the filter" }));
  markCurrentCommand();
}

function commandButton(name, label) {
  const button = el("button", { type: "button", class: "command-button", onclick: () => chooseCommand(name) },
    el("span", { class: "command-label", text: label }),
    label === name ? null : el("span", { class: "command-name", text: name }));
  button.dataset.command = name;
  return button;
}

function markCurrentCommand() {
  document.querySelectorAll("#command-list .command-button").forEach((button) => {
    const current = button.dataset.command === currentCommand;
    button.classList.toggle("selected", current);
    button.setAttribute("aria-pressed", String(current));
  });
}

async function chooseCommand(name) {
  currentCommand = name;
  markCurrentCommand();
  const schema = await api(`/api/schema/${encodeURIComponent(selectedVersion)}/${name}`);
  if (name !== currentCommand) return; // another one was chosen meanwhile
  currentSchema = schema;
  $("command-title").textContent = name;
  $("command-mode").hidden = false;
  $("command-actions").hidden = false;
  $("command-skip").checked = false;
  $("command-result").replaceChildren();
  $("command-json").value = "{}";
  setCommandMode("form", presetFor(name));
  // On a narrow window the form is below the buttons.
  if (window.matchMedia("(max-width: 860px)").matches) $("command-title").scrollIntoView({ block: "center" });
}

function presetFor(name) {
  const tag = settings ? settings.values.default_id_tag : undefined;
  if (name === "RemoteStartTransaction") return { idTag: tag };
  if (name === "RequestStartTransaction") {
    return { idToken: { idToken: tag, type: "Central" }, remoteStartId: Math.floor(Date.now() / 1000) };
  }
  if (["RemoteStopTransaction", "RequestStopTransaction"].includes(name)) {
    const active = activeTransaction();
    return active ? { transactionId: active.id } : {};
  }
  return {};
}

// Quick actions: the everyday commands, sent with one click to the chosen connector. Each
// entry is [label, message for 1.6, message for 2.0.1, options].

const CONFIRM_MS = 4000;
let quickBusy = false;

const triggerAction = (message) => [
  (c) => ["TriggerMessage", { requestedMessage: message, connectorId: c.evse }],
  (c) => ["TriggerMessage", { requestedMessage: message, evse: { id: c.evse, connectorId: c.connector } }],
];
const availabilityAction = (status) => [
  (c) => ["ChangeAvailability", { connectorId: c.evse, type: status }],
  (c) => ["ChangeAvailability", { operationalStatus: status, evse: { id: c.evse, connectorId: c.connector } }],
];
const quickTag = () => (settings ? settings.values.default_id_tag : "TEST-TAG");

const QUICK_ACTIONS = [
  ["Charging", [
    ["Start charging",
      (c) => ["RemoteStartTransaction", { connectorId: c.evse, idTag: quickTag() }],
      (c) => ["RequestStartTransaction", {
        evseId: c.evse,
        remoteStartId: Math.floor(Date.now() / 1000),
        idToken: { idToken: quickTag(), type: "Central" },
      }],
      { startsTransaction: true }],
    ["Stop charging",
      () => ["RemoteStopTransaction", { transactionId: activeTransaction().id }],
      () => ["RequestStopTransaction", { transactionId: activeTransaction().id }],
      { needsTransaction: true }],
  ]],
  ["Connector", [
    ["Unlock",
      (c) => ["UnlockConnector", { connectorId: c.evse }],
      (c) => ["UnlockConnector", { evseId: c.evse, connectorId: c.connector }]],
    ["Set available", ...availabilityAction("Operative")],
    ["Set unavailable", ...availabilityAction("Inoperative")],
  ]],
  ["Ask the charger for", [
    ["Status", ...triggerAction("StatusNotification")],
    ["Meter values", ...triggerAction("MeterValues")],
    ["Boot details",
      () => ["TriggerMessage", { requestedMessage: "BootNotification" }],
      () => ["TriggerMessage", { requestedMessage: "BootNotification" }]],
  ]],
  ["Restart charger", [
    ["Soft reset", () => ["Reset", { type: "Soft" }], () => ["Reset", { type: "OnIdle" }], { confirm: true }],
    ["Hard reset", () => ["Reset", { type: "Hard" }], () => ["Reset", { type: "Immediate" }], { confirm: true }],
  ]],
];

function buildQuickActions() {
  const card = el("section", { class: "card quick-card", id: "quick-card" },
    el("div", { class: "form-head" },
      el("h2", { text: "Quick actions" }),
      el("div", { class: "toolbar" },
        el("span", { class: "quick-state", id: "quick-state" }),
        el("select", { id: "quick-connector", ariaLabel: "Connector for the quick actions", onchange: updateQuickActions }))),
    el("div", { class: "quick-groups" }, ...QUICK_ACTIONS.map(([title, actions]) => el("div", { class: "quick-group" },
      el("h3", { text: title }),
      el("div", { class: "toolbar" }, ...actions.map(quickActionButton))))),
    el("p", { class: "quick-result", id: "quick-result", role: "status" }));
  $("tab-commands").prepend(card);
}

function quickActionButton([label, build16, build201, options = {}]) {
  const button = el("button", {
    class: "btn btn-secondary", type: "button", text: label,
  });
  if (options.needsTransaction) button.dataset.needsTransaction = "1";
  if (options.startsTransaction) button.dataset.startsTransaction = "1";
  let timer = null;
  const disarm = () => {
    clearTimeout(timer);
    timer = null;
    button.textContent = label;
    button.classList.remove("btn-confirm");
  };
  button.addEventListener("click", () => {
    if (options.confirm && timer === null) { // a reset ends a charging session: ask for a second click
      button.style.minWidth = `${button.offsetWidth}px`; // the second click must hit the same place
      button.textContent = "Confirm?";
      button.classList.add("btn-confirm");
      timer = setTimeout(disarm, CONFIRM_MS);
      return;
    }
    disarm();
    const build = stationNow.version === "1.6" ? build16 : build201;
    sendQuick(label, ...build(quickConnector()));
  });
  if (options.confirm) button.addEventListener("blur", disarm);
  return button;
}

// The connector chosen for the quick actions. On 1.6 "evse" is the connector number.
function quickConnector() {
  const [evse, connector] = ($("quick-connector").value || "1:1").split(":").map(Number);
  return { evse, connector };
}

function activeTransaction() {
  if (!stationNow) return undefined;
  return stationNow.transactions.find((t) => t.active && t.evse === quickConnector().evse);
}

function quickChoices(station) {
  const v16 = station.version === "1.6";
  const choices = new Map();
  const add = (evse, connector) => {
    if (evse > 0) choices.set(`${evse}:${connector ?? 1}`, connectorTitle({ evse, connector: connector ?? 1 }, station.version));
  };
  for (const c of Object.values(station.connectors)) add(c.evse, c.connector);
  // A charger that hasn't sent a status yet: what its configuration says, or at least number 1.
  const count = v16 ? Number((station.config.NumberOfConnectors || {}).value) || 0 : 0;
  for (let n = 1; n <= Math.min(count, 20); n += 1) add(n, null);
  if (!choices.size) add(1, 1);
  return [...choices].sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }));
}

function updateQuickActions() {
  const station = stationNow;
  if (!station) return;
  const select = $("quick-connector");
  const choices = quickChoices(station);
  if ([...select.options].map((o) => o.value).join() !== choices.map(([value]) => value).join()) {
    const previous = select.value;
    select.replaceChildren(...choices.map(([value, text]) => new Option(text, value)));
    if (choices.some(([value]) => value === previous)) select.value = previous;
  }
  const { evse, connector } = quickConnector();
  const now = Object.values(station.connectors)
    .find((c) => c.evse === evse && (station.version === "1.6" || (c.connector ?? 1) === connector));
  const active = activeTransaction();
  $("quick-state").textContent = station.connected
    ? `${(now && now.status) || "Status not reported yet"}, ${active ? `transaction ${active.id}` : "no transaction"}`
    : "Charger disconnected";
  document.querySelectorAll("#quick-card button").forEach((button) => {
    const missing = Boolean(button.dataset.needsTransaction) && !active;
    button.disabled = quickBusy || !station.connected || missing;
    // The likely next step stands out: start, or stop while a transaction runs.
    const next = Boolean(active ? button.dataset.needsTransaction : button.dataset.startsTransaction);
    button.classList.toggle("btn-primary", next);
    button.classList.toggle("btn-secondary", !next);
    button.title = missing && station.connected
      ? "No running transaction is known on this connector. To stop one by its ID, use Stop charging in the list below." : "";
  });
}

function showQuickResult(tone, text) {
  $("quick-result").className = `quick-result ${tone}`;
  $("quick-result").textContent = text;
}

async function sendQuick(label, action, payload) {
  const id = selectedId;
  quickBusy = true;
  updateQuickActions();
  showQuickResult("", `${label}: waiting for the charger`);
  let tone = "bad";
  let text = "could not reach the CSMS";
  try {
    const result = await api(stationPath("/commands"), { action, payload });
    tone = resultTone(result);
    text = describeResult(result);
    if (result.problem) text += `. ${result.problem}`;
  } catch (error) {
    // The text above already says so.
  }
  quickBusy = false;
  updateQuickActions();
  if (id === selectedId) showQuickResult(tone, `${label} (${action}): ${text}`);
}

function setCommandMode(mode, value) {
  commandMode = mode;
  document.querySelectorAll("#command-mode button").forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === mode);
  });
  $("command-form").hidden = mode !== "form";
  $("command-json").hidden = mode !== "json";
  if (mode === "form") {
    currentForm = objectFields(currentSchema, value || {});
    $("command-form").replaceChildren(currentForm.node);
    if (!Object.keys(currentSchema.properties || {}).length) {
      $("command-form").replaceChildren(el("p", { class: "meta", text: "This command has no fields." }));
    }
  } else {
    $("command-json").value = JSON.stringify(value || {}, null, 2);
  }
}

function switchCommandMode(mode) {
  if (mode === commandMode || !currentCommand) return;
  if (mode === "json") {
    setCommandMode("json", currentForm.get() || {});
    return;
  }
  try {
    const parsed = JSON.parse($("command-json").value || "{}");
    if (typeof parsed !== "object" || Array.isArray(parsed) || parsed === null) throw new Error("not an object");
    setCommandMode("form", parsed);
  } catch (error) {
    toast("Fix the JSON first. It must be a valid object.");
  }
}

// Builds inputs from a JSON schema. Each builder returns { node, get }, and get() gives
// undefined for anything left empty, so optional fields stay off the wire.
function objectFields(schema, value) {
  const required = schema.required || [];
  const properties = Object.entries(schema.properties || {});
  properties.sort(([a], [b]) => required.includes(b) - required.includes(a));
  const fields = properties.map(([name, property]) => [name,
    buildField(name, property, value ? value[name] : undefined, required.includes(name))]);
  return {
    node: el("div", {}, ...fields.map(([, field]) => field.node)),
    get() {
      const result = {};
      let filled = false;
      for (const [name, field] of fields) {
        const fieldValue = field.get();
        if (fieldValue !== undefined) {
          result[name] = fieldValue;
          filled = true;
        }
      }
      return filled ? result : undefined;
    },
  };
}

function buildField(name, schema, value, required) {
  if (schema.type === "object" && schema.properties) return objectGroup(name, schema, value, required);
  if (schema.type === "array" && schema.items && schema.items.type === "object") return arrayGroup(name, schema, value, required);
  return inputField(name, schema, value, required);
}

function objectGroup(name, schema, value, required) {
  const inner = objectFields(schema, value);
  return {
    node: el("fieldset", { class: "group" },
      el("legend", { text: name, class: required ? "required" : "" }), inner.node),
    get: () => inner.get(),
  };
}

function arrayGroup(name, schema, value, required) {
  const items = [];
  const list = el("div", {});
  const add = (itemValue) => {
    const inner = objectFields(schema.items, itemValue);
    const entry = { get: () => inner.get() };
    const node = el("div", { class: "group-item" }, inner.node, el("div", { class: "group-actions" },
      el("button", {
        class: "btn btn-secondary btn-small",
        type: "button",
        text: "Remove",
        onclick: () => {
          items.splice(items.indexOf(entry), 1);
          node.remove();
        },
      })));
    items.push(entry);
    list.append(node);
  };
  (Array.isArray(value) ? value : []).forEach(add);
  if (!items.length && required) add();
  return {
    node: el("fieldset", { class: "group" },
      el("legend", { text: name, class: required ? "required" : "" }), list,
      el("button", { class: "btn btn-secondary btn-small", type: "button", text: "Add", onclick: () => add() })),
    get() {
      const values = items.map((item) => item.get()).filter((item) => item !== undefined);
      return values.length ? values : undefined;
    },
  };
}

function inputField(name, schema, value, required) {
  const id = `field-${Math.random().toString(36).slice(2)}`;
  const { input, get } = buildInput(id, schema, value);
  const hint = schema.description ? schema.description.replace(/\s+/g, " ").trim() : "";
  return {
    node: el("div", { class: "field" },
      el("label", { for: id, htmlFor: id, text: name, class: required ? "required" : "", title: hint }), input),
    get,
  };
}

function buildInput(id, schema, value) {
  if (schema.enum) {
    const input = el("select", { id }, el("option", { value: "", text: "" }),
      ...schema.enum.map((option) => el("option", { value: option, text: option })));
    if (value !== undefined) input.value = value;
    return { input, get: () => input.value || undefined };
  }
  if (schema.type === "boolean") {
    const input = el("select", { id }, el("option", { value: "", text: "" }),
      el("option", { value: "true", text: "true" }), el("option", { value: "false", text: "false" }));
    if (value !== undefined) input.value = String(value);
    return { input, get: () => (input.value === "" ? undefined : input.value === "true") };
  }
  if (schema.type === "integer" || schema.type === "number") {
    const input = el("input", { id, type: "number", step: schema.type === "integer" ? "1" : "any" });
    if (value !== undefined) input.value = value;
    if (schema.minimum !== undefined) input.min = schema.minimum;
    if (schema.maximum !== undefined) input.max = schema.maximum;
    return { input, get: () => (input.value === "" ? undefined : Number(input.value)) };
  }
  if (schema.type === "array") {
    // A list of plain values, such as GetConfiguration keys.
    const input = el("input", { id, placeholder: "Separate values with commas" });
    if (Array.isArray(value)) input.value = value.join(", ");
    const numeric = schema.items && ["integer", "number"].includes(schema.items.type);
    return {
      input,
      get() {
        const parts = input.value.split(",").map((part) => part.trim()).filter(Boolean);
        if (!parts.length) return undefined;
        return numeric ? parts.map(Number) : parts;
      },
    };
  }
  if (schema.type && schema.type !== "string") {
    // An object with no declared fields, such as vendor data: JSON text, or empty.
    const input = el("textarea", { id, rows: 3, placeholder: "JSON" });
    if (value !== undefined) input.value = JSON.stringify(value);
    return {
      input,
      get() {
        if (!input.value.trim()) return undefined;
        try { return JSON.parse(input.value); } catch (error) { return input.value; }
      },
    };
  }
  const placeholder = schema.format === "date-time" ? "2026-01-31T10:00:00Z" : "";
  const input = el("input", { id, placeholder });
  if (schema.maxLength) input.maxLength = schema.maxLength;
  if (value !== undefined) input.value = value;
  return { input, get: () => input.value || undefined };
}

async function sendCommand() {
  let payload;
  if (commandMode === "form") {
    payload = currentForm.get() || {};
  } else {
    try {
      payload = JSON.parse($("command-json").value || "{}");
    } catch (error) {
      showResult("bad", "This is not valid JSON", error.message);
      return;
    }
  }
  const button = $("command-send");
  button.disabled = true;
  button.textContent = "Waiting for the charger";
  const validate = !$("command-skip").checked;
  try {
    const result = await api(stationPath("/commands"), { action: currentCommand, payload, validate });
    renderCommandResult(result);
  } catch (error) {
    showResult("bad", "Could not reach the CSMS");
  }
  button.disabled = false;
  button.textContent = "Send";
}

function resultTone(result) {
  if (result.outcome !== "result") return "bad";
  const status = answerStatus(result.payload);
  const good = !status || ["Accepted", "Unlocked", "Scheduled"].includes(status);
  return result.problem || !good ? "warn" : "ok";
}

function renderCommandResult(result) {
  if (result.outcome === "result") {
    const status = answerStatus(result.payload);
    const title = `${status || "Answered"} in ${result.latency_ms} ms`;
    showResult(resultTone(result), title, JSON.stringify(result.payload, null, 2), result.problem);
  } else if (result.outcome === "call_error") {
    showResult("bad", `Charger answered with an error: ${result.error}`, JSON.stringify(result.details || {}, null, 2));
  } else if (result.outcome === "timeout") {
    showResult("bad", result.error);
  } else {
    showResult("bad", `Not sent. ${result.error}`);
  }
}

function showResult(tone, title, body, note) {
  $("command-result").replaceChildren(el("div", { class: `result ${tone}` },
    el("div", { class: "result-head", text: title }),
    note ? el("p", { class: "error", text: note }) : null,
    body ? el("pre", { text: body }) : null));
}

// Configuration

function renderConfig(station) {
  const v16 = station.version === "1.6";
  $("config-note").textContent = v16
    ? "Reads with GetConfiguration and writes with ChangeConfiguration."
    : "Reads with GetBaseReport, whose results arrive as NotifyReport messages, and writes with SetVariables.";
  $("config-read").disabled = !station.connected;
  const json = JSON.stringify(station.config);
  if (json === lastConfigJson) return;
  lastConfigJson = json;
  drawConfigRows();
}

function drawConfigRows() {
  if (!stationNow) return;
  const filter = $("config-filter").value.trim().toLowerCase();
  const items = Object.values(stationNow.config)
    .filter((item) => item.key.toLowerCase().includes(filter))
    .sort((a, b) => a.key.localeCompare(b.key));
  $("no-config").hidden = items.length > 0;
  $("no-config").textContent = Object.keys(stationNow.config).length ? "Nothing matches the filter" : "Nothing read yet";
  $("config-rows").replaceChildren(...items.map(configRow));
}

function configRow(item) {
  if (item.readonly) {
    return el("tr", {}, el("td", { text: item.key }), el("td", { text: item.value ?? "" }),
      el("td", { class: "meta", text: "Read only" }));
  }
  const input = el("input", { class: "config-value", value: item.value ?? "", ariaLabel: item.key });
  return el("tr", {}, el("td", { text: item.key }), el("td", {}, input), el("td", {},
    quickButton("Set", () => configWrite(item, input.value))));
}

function configWrite(item, value) {
  if (stationNow.version === "1.6") return ["ChangeConfiguration", { key: item.key, value }];
  const entry = { attributeValue: value, component: item.component, variable: item.variable };
  if (item.attribute_type !== "Actual") entry.attributeType = item.attribute_type;
  return ["SetVariables", { setVariableData: [entry] }];
}

async function readConfig() {
  const button = $("config-read");
  button.disabled = true;
  const [action, payload] = stationNow.version === "1.6"
    ? ["GetConfiguration", {}]
    : ["GetBaseReport", { requestId: Math.floor(Date.now() / 1000), reportBase: "FullInventory" }];
  try {
    const result = await api(stationPath("/commands"), { action, payload });
    toast(`${action}: ${describeResult(result)}`);
  } catch (error) {
    toast(`${action}: could not reach the CSMS`);
  }
  button.disabled = false;
}

// Messages

function directionLabel(frame) {
  if (frame.dir === "rx") return { text: "Charger to CSMS", cls: "rx" };
  if (frame.dir === "tx") return { text: "CSMS to charger", cls: "tx" };
  return { text: "", cls: "" };
}

function frameMatches(frame, filter, problemsOnly) {
  if (problemsOnly && !frame.problem) return false;
  if (!filter) return true;
  return [frame.action, frame.summary, frame.raw, frame.type]
    .some((part) => (part || "").toLowerCase().includes(filter));
}

function renderMessages() {
  const filter = $("message-filter").value.trim().toLowerCase();
  const problemsOnly = $("problems-only").checked;
  const visible = frames.filter((frame) => frameMatches(frame, filter, problemsOnly)).reverse();
  const rows = [];
  for (const frame of visible.slice(0, MAX_ROWS)) {
    rows.push(messageRow(frame));
    if (expanded.has(frame.seq)) rows.push(rawRow(frame));
  }
  const wrap = document.querySelector(".messages-wrap");
  const keep = wrap.scrollTop;
  $("message-rows").replaceChildren(...rows);
  wrap.scrollTop = keep;
  $("no-messages").hidden = visible.length > 0;
}

function messageRow(frame) {
  const direction = directionLabel(frame);
  const classes = ["row"];
  if (frame.problem) classes.push("problem");
  if (frame.dir === "note") classes.push("note");
  return el("tr", {
    class: classes.join(" "),
    tabIndex: 0,
    onclick: () => toggleFrame(frame.seq),
    onkeydown: (event) => {
      if (event.key === "Enter") toggleFrame(frame.seq);
    },
  },
  el("td", { class: "time", text: localTime(frame.t, true) }),
  el("td", { class: `dir ${direction.cls}`, text: direction.text }),
  el("td", { text: frame.type === "NOTE" ? "" : frame.type }),
  el("td", { text: frame.action }),
  el("td", {}, frame.problem ? el("span", { class: "problem-text", text: frame.problem }) : null,
    frame.problem && frame.problem.includes(frame.summary) ? "" : frame.summary),
  el("td", { class: "num", text: frame.latency_ms ?? "" }));
}

function rawRow(frame) {
  let text = frame.raw;
  try { text = JSON.stringify(JSON.parse(frame.raw), null, 2); } catch (error) { /* shown as it came */ }
  return el("tr", { class: "raw-row" }, el("td", { colSpan: 6 }, el("pre", { text })));
}

function toggleFrame(seq) {
  if (expanded.has(seq)) expanded.delete(seq);
  else expanded.add(seq);
  renderMessages();
}

// Settings

function fillSelect(id, values, current) {
  $(id).replaceChildren(...values.map((value) => el("option", { value, text: value })));
  $(id).value = current;
}

function tagRow(tag = "", status = "Accepted") {
  const select = el("select", { class: "tag-status", ariaLabel: "Tag status" },
    ...settings.choices.tag_status.map((value) => el("option", { value, text: value })));
  select.value = status;
  const row = el("div", { class: "tag-row" },
    el("input", { class: "tag-name", value: tag, maxLength: 20, placeholder: "Tag ID", ariaLabel: "Tag ID" }),
    select,
    el("button", { class: "btn btn-secondary btn-small", type: "button", text: "Remove", onclick: () => row.remove() }));
  return row;
}

async function loadSettings() {
  settings = await api("/api/settings");
}

async function openSettings() {
  await loadSettings();
  const { values, choices } = settings;
  fillSelect("set-boot_status", choices.boot_status, values.boot_status);
  fillSelect("set-data_transfer_status", choices.data_transfer_status, values.data_transfer_status);
  fillSelect("set-unknown_tag_status", choices.unknown_tag_status, values.unknown_tag_status);
  for (const name of ["heartbeat_interval", "response_timeout", "default_id_tag", "ws_port"]) {
    $(`set-${name}`).value = values[name];
  }
  $("tag-rows").replaceChildren(...Object.entries(values.id_tags).map(([tag, status]) => tagRow(tag, status)));
  $("settings-error").hidden = true;
  $("settings-dialog").showModal();
}

async function saveSettings() {
  const id_tags = {};
  document.querySelectorAll("#tag-rows .tag-row").forEach((row) => {
    const tag = row.querySelector(".tag-name").value.trim();
    if (tag) id_tags[tag] = row.querySelector(".tag-status").value;
  });
  const values = {
    boot_status: $("set-boot_status").value,
    data_transfer_status: $("set-data_transfer_status").value,
    unknown_tag_status: $("set-unknown_tag_status").value,
    default_id_tag: $("set-default_id_tag").value.trim(),
    heartbeat_interval: Number($("set-heartbeat_interval").value),
    response_timeout: Number($("set-response_timeout").value),
    ws_port: Number($("set-ws_port").value),
    id_tags,
  };
  const result = await api("/api/settings", values);
  if (result.ok) {
    await loadSettings();
    $("settings-dialog").close();
    toast("Settings saved");
  } else {
    $("settings-error").textContent = result.error;
    $("settings-error").hidden = false;
  }
}

// Wiring

buildQuickActions();
document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    activeTab = tab.dataset.tab;
    document.querySelectorAll(".tab").forEach((other) => other.classList.toggle("active", other === tab));
    for (const name of ["overview", "commands", "config", "messages"]) {
      $(`tab-${name}`).hidden = name !== activeTab;
    }
  });
});
document.querySelectorAll("#command-mode button").forEach((button) => {
  button.addEventListener("click", () => switchCommandMode(button.dataset.mode));
});
$("command-filter").addEventListener("input", renderCommandList);
$("command-send").addEventListener("click", sendCommand);
$("config-read").addEventListener("click", readConfig);
$("config-filter").addEventListener("input", drawConfigRows);
$("message-filter").addEventListener("input", renderMessages);
$("problems-only").addEventListener("change", renderMessages);
$("clear-messages").addEventListener("click", async () => {
  await api(stationPath("/frames/clear"), {});
  frames = [];
  expanded = new Set();
  renderMessages();
});
$("open-logs").addEventListener("click", async () => {
  const result = await api("/api/logs/open", {});
  if (!result.ok) toast(result.error);
});
$("forget").addEventListener("click", async () => {
  const result = await api(stationPath("/forget"), {});
  if (result.ok) selectStation(null);
  else toast(result.error);
});
$("open-settings").addEventListener("click", openSettings);
$("settings-cancel").addEventListener("click", () => $("settings-dialog").close());
$("settings-save").addEventListener("click", saveSettings);
$("add-tag").addEventListener("click", () => $("tag-rows").append(tagRow()));
$("charger-host").addEventListener("change", () => {
  try {
    localStorage.setItem(HOST_KEY, $("charger-host").value);
  } catch {
    // Not remembered: the choice still applies until the page is reloaded.
  }
  poll();
});
$("copy-url").addEventListener("click", async () => {
  const url = $("copy-url").dataset.url;
  try {
    await navigator.clipboard.writeText(url);
    toast(`Copied ${url}. Add the charger's ID to the end.`);
  } catch (error) {
    toast(url);
  }
});

$("open-network").addEventListener("click", () => {
  showNetwork(!showingNetwork);
  if (!showingNetwork) poll();
});
$("net-filter").addEventListener("input", renderNetwork);
$("net-problems-only").addEventListener("change", renderNetwork);
$("net-test").addEventListener("click", testPublic);
$("net-clear").addEventListener("click", async () => {
  await api("/api/network/clear", {});
  netEvents = [];
  renderNetwork();
});
$("net-open-logs").addEventListener("click", async () => {
  const result = await api("/api/logs/open", {});
  if (!result.ok) toast(result.error);
});
$("public-toggle").addEventListener("click", togglePublic);
$("public-start").addEventListener("click", startPublic);
$("public-cancel").addEventListener("click", () => $("public-dialog").close());
$("public-form").addEventListener("submit", (event) => { event.preventDefault(); startPublic(); });
$("copy-public").addEventListener("click", async () => {
  const url = $("copy-public").dataset.url;
  try {
    await navigator.clipboard.writeText(url);
    toast(`Copied ${url}. Add the charger's ID to the end.`);
  } catch (error) {
    toast(url);
  }
});

loadSettings().catch(() => {});
poll();
setInterval(poll, POLL_MS);
