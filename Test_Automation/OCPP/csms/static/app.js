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

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

// Small conveniences kept in this browser. Losing them never matters.
function remember(key, value) {
  try { localStorage.setItem(key, value); } catch (error) { /* private window */ }
}

function recall(key) {
  try { return localStorage.getItem(key); } catch (error) { return null; }
}

async function copyText(text, button) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    toast(`Copy this: ${text}`);
    return;
  }
  const use = button.querySelector("use");
  const label = button.querySelector("span");
  use.setAttribute("href", "#i-check");
  if (label) label.textContent = "Copied";
  else toast(`Copied ${text}`);
  setTimeout(() => {
    use.setAttribute("href", "#i-copy");
    if (label) label.textContent = "Copy";
  }, 2000);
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
    let overview;
    try {
      overview = await api("/api/overview");
    } catch (error) {
      setLink(false);
      return;
    }
    if (linkLost) { // the CSMS was restarted: its message numbers begin again, and so must the page
      window.location.reload();
      return;
    }
    setLink(true);
    renderOverview(overview);
    await pollNetwork();
    if (selectedId) await refreshStation();
    if (view === "oca") await ocaPoll();
  } catch (error) {
    console.error(error); // the next poll tries again
  } finally {
    polling = false;
  }
}

let linkLost = false;

function setLink(ok) {
  linkLost = !ok;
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

function pickHost(addresses) {
  const select = $("charger-host");
  const shown = [...select.options].map((option) => option.value);
  if (shown.join() !== addresses.join()) {
    // Rebuilt only when the PC's networks change, so an open list isn't disturbed.
    const previous = select.value;
    select.replaceChildren(
      ...addresses.map((address) => new Option(hostLabel(address), address)),
    );
    const wanted = [previous, recall(HOST_KEY)].find((a) => addresses.includes(a));
    if (wanted) select.value = wanted;
  }
  return select.value || addresses[0];
}

// What the main area shows: "connect" (how to connect a charger), "network", "station" or
// "oca" (the OCA tests, in oca.js).

const LAST_STATION_KEY = "csms.lastStation";
const CHARGER_ID_KEY = "csms.chargerId";
let view = null;
let knownConnected = null; // IDs connected at the last poll, to notice a new one

function showView(name) {
  view = name;
  $("connect").hidden = name !== "connect";
  $("network").hidden = name !== "network";
  $("detail").hidden = name !== "station";
  $("oca").hidden = name !== "oca";
  $("open-oca").classList.toggle("selected", name === "oca");
  $("open-connect").classList.toggle("selected", name === "connect");
  $("open-network").classList.toggle("selected", name === "network");
}

function renderOverview(overview) {
  const { server, stations, refused } = overview;
  $("data-folder-banner").hidden = Boolean(overview.data_folder);
  const failing = stations.filter((s) => s.logging_error);
  $("logging-banner").hidden = failing.length === 0;
  $("logging-banner").textContent = failing
    .map((s) => `LOGGING FAILED for ${s.id}: ${s.logging_error}`).join(" | ");
  $("restart-banner").hidden = !server.restart_needed;
  $("restart-banner").textContent = "The port setting has changed. Restart the CSMS to use it. "
    + `Charge points still connect on port ${server.port}.`;
  renderListenWarnings(server);
  renderPublic(overview.public);
  pickStation(stations);
  renderConnect(server, refused);
  ocaOverview(overview);

  $("no-stations").hidden = stations.length > 0;
  $("station-list").replaceChildren(...stations.map(stationItem));
}

// Opens the right page by itself: the last charger used, or one that has just connected.
function pickStation(stations) {
  const ids = stations.map((s) => s.id);
  const connected = stations.filter((s) => s.connected).map((s) => s.id);
  const before = knownConnected;
  knownConnected = new Set(connected);
  if (before === null) {
    const last = recall(LAST_STATION_KEY);
    const wanted = connected.includes(last) ? last : connected[0] || ids[0];
    if (wanted) selectStation(wanted);
    else showConnect();
    return;
  }
  if (selectedId && !ids.includes(selectedId)) showConnect();
  const arrived = connected.find((id) => !before.has(id));
  if (arrived && view === "connect") {
    selectStation(arrived);
    toast(`${arrived} connected`);
  }
}

// Connect a charger

const RECENT_MS = 120000;
let connectMode = recall("csms.connectMode") === "sim" ? "sim" : "lan"; // remembered
let lastServer = null;
let lastRefused = [];

function showConnect() {
  selectStation(null);
  showView("connect");
}

function renderConnect(server, refused) {
  lastServer = server;
  lastRefused = refused;
  const lan = connectMode === "lan";
  const pub = publicStatus;
  const open = Boolean(pub && pub.state !== "off");
  const id = $("charger-id").value.trim();
  const addresses = server.addresses;
  const lanHost = pickHost(addresses);
  document.querySelectorAll("#connect-mode button").forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === connectMode);
    button.setAttribute("aria-pressed", String(button.dataset.mode === connectMode));
  });
  $("connect-mode").hidden = !pub;
  $("host-field").hidden = !lan || addresses.length < 2;
  $("sim-setup").hidden = lan || open;
  $("sim-open").hidden = lan || !open;

  const host = lan ? lanHost : pub && pub.host;
  const port = lan ? server.port : pub && pub.port;
  // Through Cloudflare: held back until public DNS knows the new name, or a charger that
  // looks too early remembers "not found" for minutes.
  const dnsWait = !lan && open && pub.via === "cloudflare" && pub.dns_ready === false;
  const ready = Boolean(host && port && (lan || open)) && !dnsWait;
  $("address").hidden = !ready;
  if (ready) renderAddress(host, port, id, lan, !lan && pub.scheme === "wss");
  bleTarget = ready ? { scheme: !lan && pub.scheme === "wss" ? "wss" : "ws", host, port, id } : null;
  renderBlePlan();
  if (!lan && open) renderAllowed(id);

  $("refused-box").hidden = refused.length === 0;
  $("refused-list").replaceChildren(...refused.slice(0, 5).map((item) => el("li", {},
    el("strong", { text: item.reason }),
    el("div", { text: `${localTime(item.t)} from ${item.remote}, path ${item.path}` }))));
  renderWaiting(ready, lan, dnsWait);
}

// secure: the public address goes through Cloudflare (wss://, port 443, no port in the URL)
function renderAddress(host, port, id, lan, secure = false) {
  const path = `/${encodeURIComponent(id)}`;
  const url = secure ? `wss://${host}${path}` : `ws://${host}:${port}${path}`;
  $("charger-url").textContent = url;
  $("copy-url").disabled = !id && !lan;
  if (id) $("address-note").textContent = "If the charger has separate fields, use these:";
  else if (lan) $("address-note").textContent = "Type the charger's ID above to complete the address. Without one, the charger is listed by its IP address.";
  else $("address-note").textContent = "Type the charger's ID above to complete the address.";
  const parts = [["Server", secure ? `wss://${host}` : host], ["Port", String(port)], ["Path", path]];
  const key = JSON.stringify(parts);
  if ($("address-parts").dataset.key === key) return; // keeps the "Copied" tick and the focus
  $("address-parts").dataset.key = key;
  $("address-parts").replaceChildren(...parts.map(([name, value]) => {
    const button = el("button", { class: "icon-btn", type: "button", title: `Copy ${name.toLowerCase()}`, ariaLabel: `Copy ${name.toLowerCase()}` }, icon("copy"));
    button.addEventListener("click", () => copyText(value, button));
    return el("div", {}, el("dt", { text: name }), el("dd", {}, el("code", { text: value }), button));
  }));
}

function renderAllowed(id) {
  const allowed = publicStatus.allowed_ids;
  $("sim-allowed").textContent = allowed.length
    ? `Only these IDs can connect through the public address: ${allowed.join(", ")}.`
    : "Any charger ID can connect through the public address.";
  const missing = Boolean(id && allowed.length && !allowed.includes(id));
  $("public-allow").hidden = !missing;
  $("public-allow").textContent = `Also allow ${id}`;
  $("net-test").hidden = publicStatus.state !== "on";
}

// Tells the user what the last attempt did, so the log is only needed for hard cases.
function renderWaiting(ready, lan, dnsWait = false) {
  const recent = (item) => item && Date.now() - new Date(item.t).getTime() < RECENT_MS;
  const refused = recent(lastRefused[0]) ? lastRefused[0] : null;
  const failed = netEvents.filter((e) => e.level === "problem" && ["Local", "Public"].includes(e.where)).pop();
  let text = "Waiting for a charger. Its page opens here when it connects.";
  let tone = "";
  if (!ready) {
    if (lan) text = "This PC isn't on a network. Connect it to the charger's network first.";
    else if (dnsWait) text = "Cloudflare is publishing the new address. This can take a few minutes. It shows here once the internet can find it, so the charger doesn't look it up too early.";
    else if (publicStatus && publicStatus.state !== "off") text = "Opening the public address. This takes a few seconds.";
    else text = "Open the public address to get the charger's address.";
    tone = "idle";
  } else if (refused) {
    text = `A charger at ${refused.remote} tried at ${localTime(refused.t)} and was refused: ${refused.reason}`;
    tone = "bad";
  } else if (recent(failed)) {
    text = `Last attempt failed at ${localTime(failed.t)}: ${failed.text}`;
    tone = "bad";
  }
  $("waiting").className = `waiting ${tone}`;
  if ($("waiting-text").textContent !== text) $("waiting-text").textContent = text;
}

// Configure the charger over Bluetooth (csms/ble_config.py). "Set up charger" does it all:
// find, connect, take the charger's own ID, open the public address (SIM), wait until the
// address is ready (Cloudflare DNS), write it and restart. The details stay available.
let bleTarget = null; // the address shown above: { scheme, host, port, id }
let bleConnected = false;
let bleAddress = null; // the charger connected over BLE
let bleRunning = false;
const BLE_LAST = "csms.bleCharger"; // the last charger set up from this PC
const BLE_READY_WAIT_MS = 6 * 60 * 1000; // Cloudflare has needed 3.5 min to publish a name
const BLE_STEPS = ["Find the charger", "Connect over Bluetooth", "Get the address for the charger", "Write the address", "Restart the charger"];

function bleBusy(text) {
  $("ble-status").textContent = text || "";
  const busy = Boolean(text) || bleRunning;
  for (const id of ["ble-setup", "ble-scan", "ble-write", "ble-reread", "ble-disconnect"]) $(id).disabled = busy;
  $("ble-devices").disabled = busy;
  if (!busy) renderBlePlan();
}

function bleShowError(text) {
  $("ble-error").textContent = text || "";
  $("ble-error").hidden = !text;
}

function bleSteps(current, failed = false, skip = []) {
  $("ble-steps").hidden = current < 0;
  $("ble-steps").replaceChildren(...BLE_STEPS.map((name, index) => {
    let state = index < current ? "done" : index === current ? (failed ? "failed" : "active") : "";
    if (skip.includes(index)) state = "";
    return el("li", { class: state, text: skip.includes(index) ? `${name} (skipped)` : name });
  }));
}

function renderBlePlan() {
  const ready = Boolean(bleTarget);
  $("ble-write").disabled = bleRunning || !ready || !bleConnected;
  if (!ready) {
    $("ble-plan").textContent = $("sim-open").hidden || publicStatus?.dns_ready !== false
      ? "Get an address above first (on a SIM: open the public address)."
      : "Waiting for Cloudflare to publish the address (see above).";
    return;
  }
  const { scheme, host, port, id } = bleTarget;
  const parts = [`server ${scheme}://${host}`, `port ${port}`];
  parts.push(id ? `charger ID ${id}` : "the charger ID unchanged (type one above to set it)");
  $("ble-plan").textContent = `Will write ${parts.join(", ")}. The charger dials /ocpp/<charger ID> on that server.`;
}

function renderBleLink(result) {
  bleConnected = Boolean(result.connected);
  bleAddress = bleConnected ? result.address : null;
  $("ble-connected").hidden = !bleConnected;
  $("ble-link").textContent = bleConnected ? `Connected to ${result.name || result.address} over Bluetooth.` : "";
  if (result.settings) {
    $("ble-settings").replaceChildren(...result.settings.map((row) => el("tr", {},
      el("td", { text: row.label }),
      el("td", { class: row.error ? "ble-bad" : "", text: row.error ? `Can't read: ${row.error}` : (row.value || "(blank)") }))));
    const cpid = result.settings.find((row) => row.item === "ocpp_cpid");
    if (cpid && cpid.value && !$("charger-id").value.trim()) {
      $("charger-id").value = cpid.value;
      rerenderConnect();
    }
  }
  renderBlePlan();
}

async function bleRequest(path, body, busyText) {
  bleShowError("");
  bleBusy(busyText);
  try {
    const result = await api(path, body || {});
    if (!result.ok) bleShowError(result.error || "Failed");
    return result;
  } catch (error) {
    bleShowError("Could not reach the CSMS");
    return { ok: false };
  } finally {
    bleBusy("");
  }
}

// Chargers first (their BLE name ends in _ and 4 hex digits, e.g. LCMERGERTEST_D6DC), the
// one set up last from this PC at the top and chosen.
const looksLikeCharger = (device) => /_[0-9A-F]{4}$/i.test(device.name);

async function bleScan() {
  const result = await bleRequest("/api/ble/scan", {}, "Looking for chargers over Bluetooth...");
  if (!result.ok) return [];
  const last = recall(BLE_LAST);
  const rank = (d) => (d.address === last ? 0 : looksLikeCharger(d) ? 1 : 2);
  const devices = (result.devices || []).slice().sort((x, y) => rank(x) - rank(y));
  $("ble-devices").replaceChildren(...devices.map((d) => el("option", {
    value: d.address, text: `${d.name} (${d.address}${d.rssi != null ? `, ${d.rssi} dBm` : ""})`,
  })));
  $("ble-devices").hidden = devices.length === 0;
  $("ble-status").textContent = devices.length ? "" : "No Bluetooth devices found. Is the charger powered and Bluetooth on?";
  return devices;
}

async function bleConnect() {
  const select = $("ble-devices");
  const option = select.selectedOptions[0];
  if (!option) return false;
  $("ble-result-wrap").hidden = true;
  const name = option.textContent.split(" (")[0];
  const result = await bleRequest("/api/ble/connect", { address: select.value, name }, `Connecting to ${name}...`);
  renderBleLink(result);
  return bleConnected;
}

async function bleReread() {
  renderBleLink(await bleRequest("/api/ble/read", {}, "Reading the charger's settings..."));
}

// Write bleTarget; true when every value was stored. restart: from the checkbox if not given.
async function bleWrite(restart) {
  if (!bleTarget) return false;
  if (typeof restart !== "boolean") restart = $("ble-restart").checked;
  const body = { scheme: bleTarget.scheme, host: bleTarget.host, port: bleTarget.port, charger_id: bleTarget.id, restart };
  const result = await bleRequest("/api/ble/configure", body, "Writing the address to the charger. A busy charger can take up to a minute...");
  if (!result.rows) {
    renderBleLink(result);
    return false;
  }
  $("ble-result-wrap").hidden = false;
  $("ble-result").replaceChildren(...result.rows.map((row) => el("tr", {},
    el("td", { text: row.label }),
    el("td", {}, el("code", { text: String(row.wanted) })),
    el("td", {}, el("code", { text: row.read_back == null ? "-" : row.read_back || "(blank)" })),
    el("td", { class: row.ok ? "ble-ok" : "ble-bad", text: row.ok ? "Stored" : row.error }))));
  if (result.ok) {
    if (bleAddress) remember(BLE_LAST, bleAddress);
    const allowed = result.allowed ? ` ${result.allowed} is now allowed to connect.` : "";
    toast(result.restarted
      ? `Address written. The charger is restarting and should connect here in a minute or two.${allowed}`
      : `Address written. Restart the charger to use it.${allowed}`);
  }
  if (result.restarted) renderBleLink({ connected: false });
  else if (result.ok) await bleReread(); // show what the charger holds now
  return Boolean(result.ok);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function bleSetup() {
  bleShowError("");
  bleRunning = true;
  bleBusy("");
  let step = 0;
  const fail = (text) => {
    bleSteps(step, true);
    bleShowError(text);
    return false;
  };
  try {
    bleSteps(step);
    if (!$("ble-devices").value) {
      const devices = await bleScan();
      if (!devices.length) return fail("No charger found over Bluetooth. Is it powered, with this PC within a few metres?");
      const chargers = devices.filter(looksLikeCharger);
      const known = devices[0].address === recall(BLE_LAST);
      if (!known && chargers.length !== 1) {
        bleSteps(-1);
        $("ble-status").textContent = "Pick your charger in the list, then press Set up charger again.";
        $("ble-devices").focus();
        return false;
      }
      if (!known) $("ble-devices").value = chargers[0].address;
    }
    step = 1;
    bleSteps(step);
    if (!(bleConnected && bleAddress === $("ble-devices").value) && !(await bleConnect())) {
      return fail($("ble-error").textContent || "Could not connect over Bluetooth.");
    }
    step = 2;
    bleSteps(step);
    const id = $("charger-id").value.trim();
    if (connectMode === "sim" && (!publicStatus || publicStatus.state === "off")) {
      if (!id) return fail("The charger has no ID and none is typed above. Type its ID, then press Set up charger again.");
      $("ble-status").textContent = "Opening the public address...";
      const error = await setPublic(true, [id]);
      if (error) return fail(error);
    }
    const until = Date.now() + BLE_READY_WAIT_MS;
    const lanBy = Date.now() + 3000; // a LAN address is there at once, or not at all
    while (!bleTarget) {
      if (connectMode === "lan" && Date.now() > lanBy) {
        return fail("This PC has no address on the charger's network. Connect it to the charger's Wi-Fi, LAN or hotspot, or choose Charger on a SIM.");
      }
      if (Date.now() > until) return fail("The address wasn't ready in time. See the Network log, then try again.");
      const left = Math.ceil((until - Date.now()) / 1000);
      $("ble-status").textContent = publicStatus?.dns_ready === false
        ? `Waiting for Cloudflare to publish the address, so the charger finds it at once (can take a few minutes, up to ${left} s more)...`
        : publicStatus?.state === "starting" || publicStatus?.state === "retrying"
          ? "Opening the public address (bore.pub, or a Cloudflare tunnel if bore.pub is down)..."
          : "Waiting for the address...";
      await sleep(1000);
    }
    step = 3;
    bleSteps(step);
    bleRunning = false;
    const restart = $("ble-restart").checked;
    const written = await bleWrite(restart);
    bleRunning = true;
    if (!written) return fail($("ble-error").textContent || "Some values were not stored.");
    step = restart ? 5 : 4;
    bleSteps(step, false, restart ? [] : [4]);
    $("ble-status").textContent = restart
      ? "Done. The charger is restarting; its page opens here when it connects."
      : "Done. Restart the charger to use the new address.";
    return true;
  } finally {
    bleRunning = false;
    bleBusy("");
  }
}

async function bleDisconnect() {
  renderBleLink(await bleRequest("/api/ble/disconnect", {}, "Disconnecting..."));
  $("ble-result-wrap").hidden = true;
}

function rerenderConnect() {
  if (lastServer) renderConnect(lastServer, lastRefused);
}

// Network log: relay, TCP and HTTP handshake events (csms/tunnel.py, LoggedProtocol)

const MAX_NET_ROWS = 2000;
let netEvents = [];
let lastNetSeq = 0;
let netUnseen = 0;

async function pollNetwork() {
  const fresh = await api(`/api/network?since=${lastNetSeq}`);
  if (!fresh.length) return;
  lastNetSeq = fresh[fresh.length - 1].seq;
  netEvents.push(...fresh);
  if (netEvents.length > MAX_NET_ROWS) netEvents = netEvents.slice(-MAX_NET_ROWS);
  if (view === "network") {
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

function showNetwork() {
  selectStation(null);
  showView("network");
  netUnseen = 0;
  renderNetUnseen();
  renderNetwork();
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
}

// Public address (charger on a SIM): see csms/tunnel.py

let publicStatus = null;

const PUBLIC_PILLS = {
  starting: "Opening public address",
  on: "Public address open",
  retrying: "Public address reconnecting",
};

function renderPublic(pub) {
  publicStatus = pub;
  const pill = pub && PUBLIC_PILLS[pub.state];
  $("public-pill").hidden = !pill;
  if (pill) {
    $("public-pill-text").textContent = pill;
    $("public-pill").title = `${pub.connections} connected now, ${pub.total_connections} since it opened`;
  }
  let text = "";
  if (pub && (pub.state === "retrying" || (pub.state === "starting" && pub.error))) {
    text = `Public address: ${pub.error}`;
  } else if (pub && pub.state === "on") {
    text = pub.note || "";
    if (!pub.allowed_ids.length) text += " The public address accepts any charger ID. Close it when you're done.";
  }
  $("public-banner").hidden = !text;
  $("public-banner").textContent = text.trim();
}

async function setPublic(on, ids) {
  try {
    const result = await api("/api/public", ids === undefined ? { on } : { on, ids });
    if (!result.ok) return result.error || "Failed";
    renderPublic(result.public);
    rerenderConnect();
    return null;
  } catch (error) {
    return "Could not reach the CSMS";
  }
}

function showPublicError(text) {
  $("public-error").textContent = text || "";
  $("public-error").hidden = !text;
}

async function startPublic() {
  const id = $("charger-id").value.trim();
  const any = $("public-any").checked;
  if (!any && !id) {
    showPublicError("Enter the charger's ID first, so that only this charger can connect.");
    $("charger-id").focus();
    return;
  }
  showPublicError(await setPublic(true, any ? [] : [id]));
}

async function allowPublicId() {
  const id = $("charger-id").value.trim();
  const error = await setPublic(true, [...publicStatus.allowed_ids, id]);
  toast(error || `${id} can now connect through the public address`);
}

async function stopPublic() {
  const error = await setPublic(false);
  toast(error || "Public address closed. Chargers on your own network are not affected.");
}

// Charger list

function stationItem(station) {
  const model = station.boot ? `${station.boot.vendor} ${station.boot.model}` : station.remote;
  const problems = station.problem_count
    ? el("span", { class: "count", text: station.problem_count, title: "Problems found" }) : null;
  let state = "Disconnected";
  if (station.connected) state = station.active_transactions ? "Charging session running" : "Connected";
  return el("li", {}, el("button", {
    class: `station${station.id === selectedId ? " selected" : ""}`,
    type: "button",
    onclick: () => selectStation(station.id),
  },
  el("span", { class: "station-name" },
    el("span", {}, el("span", { class: `dot${station.connected ? " on" : ""}` }), station.id), problems),
  el("span", { class: "station-sub", text: [state, model].filter(Boolean).join(", ") })));
}

function selectStation(id) {
  if (id && id === selectedId && view === "station") return;
  selectedId = id;
  selectedVersion = null;
  stationNow = null;
  frames = [];
  expanded = new Set();
  lastFrameSeq = 0;
  lastStationJson = "";
  lastConfigJson = "";
  configDrafts.clear();
  configNotes.clear();
  $("message-rows").replaceChildren();
  if (!id) return;
  remember(LAST_STATION_KEY, id);
  showView("station");
  $("detail-id").textContent = id;
  document.querySelectorAll("#station-list .station").forEach((button) => button.classList.remove("selected"));
  poll();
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
  } else if (activeTransaction()) {
    updateQuickActions(); // the session clock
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
  const boot = station.boot || {};
  const name = [boot.vendor, boot.model].filter(Boolean).join(" ");
  $("detail-id").textContent = station.id;
  $("detail-sub").textContent = station.connected
    ? [name, `OCPP ${station.version}`, `connected from ${station.remote} since ${localTime(station.connected_at)}`].filter(Boolean).join(", ")
    : `Disconnected ${localDateTime(station.disconnected_at)}: ${station.close_reason || "unknown"}`;
  const state = $("detail-state");
  state.textContent = station.connected ? "Connected" : "Disconnected";
  state.className = `badge ${station.connected ? "healthy" : "critical"}`;
  $("forget").hidden = station.connected;
  $("station-oca").hidden = station.version !== "1.6";

  const count = $("problem-count");
  count.hidden = !station.problem_count;
  count.textContent = station.problem_count;

  const whole = station.connectors["0"] || Object.values(station.connectors).find((c) => c.evse === 0);
  const facts = [
    ["Vendor", boot.vendor], ["Model", boot.model], ["Serial number", boot.serial],
    ["Firmware", boot.firmware], ["Boot reason", boot.boot_reason],
    ["Boot answer", station.boot_status], ["Whole charger", whole && [whole.status, errorText(whole)].filter(Boolean).join(", ")],
    ["Meter type", boot.meter_type],
    ["Meter serial", boot.meter_serial], ["ICCID", boot.iccid], ["IMSI", boot.imsi],
    ["Basic auth user", station.basic_user],
    ["Last message", localDateTime(station.last_seen)],
    ["Last heartbeat", localDateTime(station.last_heartbeat)],
    ["Messages", station.message_count],
  ].filter(([, value]) => value !== null && value !== undefined && value !== "");
  $("facts").replaceChildren(...facts.map(([label, value]) => el("div", {},
    el("dt", { text: label }), el("dd", { text: value }))));

  $("no-details").hidden = !station.connected || Boolean(station.boot);
  $("known-tags").replaceChildren(...knownTags(station).map((tag) => el("option", { value: tag })));
  renderTransactions(station);
  updateQuickActions();
}

function knownTags(station) {
  const listed = settings ? Object.keys(settings.values.id_tags) : [];
  return [...new Set([...listed, ...station.transactions.map((t) => t.id_tag).filter(Boolean)])];
}

function statusTone(status) {
  if (["Available", "Charging", "Finishing"].includes(status)) return "healthy";
  if (["Preparing", "Occupied", "Reserved", "SuspendedEV", "SuspendedEVSE"].includes(status)) return "info";
  if (status === "Unavailable") return "warning";
  if (status === "Faulted") return "critical";
  return "";
}

function connectorTitle(connector, version) {
  if (version === "1.6") return connector.evse === 0 ? "Whole charger (connector 0)" : `Connector ${connector.evse}`;
  if (connector.evse === 0) return "Whole station (EVSE 0)";
  return connector.connector === null ? `EVSE ${connector.evse}` : `EVSE ${connector.evse}, connector ${connector.connector}`;
}

function errorText(connector) {
  if (!connector || !connector.error_code || connector.error_code === "NoError") return "";
  return [connector.error_code, connector.vendor_error_code, connector.info].filter(Boolean).join(", ");
}

// What each status means for the person at the charger, and what to do next.
const STATUS_HINTS = {
  Available: "Ready. Plug in the car, then start charging.",
  Preparing: "Getting ready: usually the car is plugged in. You can start charging.",
  Occupied: "In use: a car is plugged in.",
  SuspendedEV: "The session is open, but the car isn't taking power.",
  SuspendedEVSE: "The session is open, but the charger isn't giving power.",
  Finishing: "Session ended. Unplug the car, or start again.",
  Reserved: "Reserved for a tag.",
  Unavailable: "Out of service. Use Set available to bring it back.",
};

function renderLive(station, connector, now, active) {
  const single = quickChoices(station).length < 2;
  $("quick-connector").hidden = single;
  $("live-title").hidden = !single;
  $("live-title").textContent = connectorTitle(connector, station.version);
  const status = (now && now.status) || "Status not reported yet";
  $("live-status").textContent = station.connected ? status : "Charger disconnected";
  $("live-status").className = `badge ${station.connected ? statusTone(status) : "critical"}`;

  const error = errorText(now);
  let hint = STATUS_HINTS[status] || "";
  if (!station.connected) hint = "The controls work again when the charger reconnects.";
  else if (error) hint = `The charger reports ${error}.`;
  else if (status === "Faulted") hint = "The charger reports a fault, with no error code.";
  else if (active && !["Charging", "SuspendedEV", "SuspendedEVSE", "Occupied"].includes(status)) hint = "A session is running.";
  $("live-hint").textContent = hint;
  $("live-hint").classList.toggle("bad", Boolean(station.connected && (error || status === "Faulted")));

  $("charge-label").textContent = active ? "Stop charging" : "Start charging";
  $("charge-icon").setAttribute("href", active ? "#i-stop" : "#i-bolt");
  $("charge-toggle").classList.toggle("btn-stop", Boolean(active));
  $("charge-toggle").classList.toggle("btn-primary", !active);
  $("charge-tag").disabled = Boolean(active);
  renderReadings(station, connector.evse, active);
}

const PHASES = ["L1", "L2", "L3"];

// A reading as [number, unit] in the unit people use (kW, kWh, A, V, %), or null.
function meterNumber(meter) {
  const value = Number(meter.value);
  if (meter.value === null || meter.value === "" || Number.isNaN(value)) return null;
  const scaled = value * 10 ** (meter.multiplier || 0);
  const unit = meter.unit || "";
  if (["W", "Wh", "VA", "var"].includes(unit)) return [scaled / 1000, `k${unit}`];
  return [scaled, unit];
}

// One figure when the charger sends a total, or the three phases side by side.
function reading(meters, measurand, digits, defaultUnit) {
  const found = meters.filter((m) => m.measurand === measurand && (!m.location || m.location === "Outlet") && meterNumber(m));
  const byPhase = PHASES.map((phase) => found.find((m) => m.phase === phase || m.phase === `${phase}-N`)).filter(Boolean);
  const total = found.find((m) => !m.phase);
  const shown = byPhase.length && (measurand !== "Power.Active.Import" || !total) ? byPhase : [total].filter(Boolean);
  if (!shown.length) return null;
  const numbers = shown.map(meterNumber);
  return {
    text: numbers.map(([value]) => value.toFixed(digits)).join(" / "),
    unit: numbers[0][1] || defaultUnit,
    phases: shown.length > 1 ? shown.map((m) => m.phase.slice(0, 2)).join(" / ") : "",
  };
}

function duration(from) {
  const seconds = Math.floor((Date.now() - new Date(from).getTime()) / 1000);
  if (Number.isNaN(seconds) || seconds < 0) return null; // the charger's clock is wrong
  const pad = (n) => String(n).padStart(2, "0");
  return `${Math.floor(seconds / 3600)}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;
}

function renderReadings(station, evse, active) {
  const meters = Object.values(station.meters[evse] || {});
  const energy = active && formatEnergy(active) !== "energy unknown" ? formatEnergy(active).split(" ") : null;
  const time = active && duration(active.started);
  const cells = [
    ["Session time", time && { text: time, unit: "" }],
    ["Session energy", energy && { text: energy[0], unit: energy[1] }],
    ["Power", reading(meters, "Power.Active.Import", 2, "kW")],
    ["Current", reading(meters, "Current.Import", 1, "A")],
    ["Voltage", reading(meters, "Voltage", 0, "V")],
    ["Battery", reading(meters, "SoC", 0, "%")],
    ["Limit offered", reading(meters, "Current.Offered", 1, "A")],
  ].filter(([, value]) => value);
  $("readings").hidden = !cells.length;
  $("readings").replaceChildren(...cells.map(([label, value]) => el("div", {},
    el("dt", { text: value.phases ? `${label} ${value.phases}` : label }),
    el("dd", {}, el("span", { text: value.text }), value.unit ? el("small", { text: value.unit === "Percent" ? "%" : value.unit }) : null))));
  const stamps = meters.map((m) => m.timestamp).filter(Boolean).sort();
  $("live-updated").textContent = stamps.length ? `Readings from ${localTime(stamps[stamps.length - 1])}` : "";

  const groups = [[null, meters], ["Whole charger", Object.values(station.meters["0"] || {})]].filter(([, list]) => list.length);
  $("all-readings").hidden = !groups.length;
  $("meter-tables").replaceChildren(...groups.map(([title, list]) => el("table", { class: "meter-table" },
    title ? el("caption", { text: title }) : null,
    el("tbody", {}, ...list
      .sort((a, b) => `${a.measurand}${a.phase}`.localeCompare(`${b.measurand}${b.phase}`))
      .map((meter) => el("tr", {},
        el("td", { text: [meter.measurand, meter.phase, meter.location].filter(Boolean).join(" ") }),
        el("td", { text: `${meter.value}${meter.multiplier ? ` x10^${meter.multiplier}` : ""} ${meter.unit || ""}` })))))));
}

// The charger's verdict. SetVariables answers per variable, not with a single status.
function answerStatus(payload) {
  if (!payload) return undefined;
  const variables = payload.setVariableResult;
  if (Array.isArray(variables) && variables.length) return variables[0].attributeStatus;
  return payload.status;
}

const STATUS_MEANINGS = {
  Accepted: "The charger accepted it",
  Rejected: "The charger refused",
  NotSupported: "The charger doesn't support this",
  NotImplemented: "The charger doesn't support this",
  UnlockFailed: "The charger could not unlock",
  Unlocked: "Unlocked",
  Scheduled: "The charger will do it when the session ends",
  RebootRequired: "Saved. Restart the charger to apply it",
};

function describeStatus(result) {
  const status = answerStatus(result.payload);
  return STATUS_MEANINGS[status] ? `${STATUS_MEANINGS[status]} (${status})` : status || "Answered";
}

function describeResult(result) {
  if (result.outcome === "result") {
    return `${describeStatus(result)}, ${result.latency_ms} ms`;
  }
  if (result.outcome === "call_error") return `The charger answered with an error: ${result.error}`;
  return result.error || "Failed";
}

function formatEnergy(transaction) {
  const { meter_start: start, meter_last: last } = transaction;
  if (start === null || last === null || start === undefined || last === undefined) return "energy unknown";
  return `${((last - start) / 1000).toFixed(3)} kWh`;
}

function renderTransactions(station) {
  $("no-transactions").hidden = station.transactions.length > 0;
  $("transactions-wrap").hidden = station.transactions.length === 0;
  $("transactions").replaceChildren(...station.transactions.map((t) => el("tr", {},
    el("td", { text: t.id }),
    el("td", { text: t.evse ?? "" }),
    el("td", { text: t.id_tag || "" }),
    el("td", { text: localDateTime(t.started) }),
    el("td", {}, t.active ? el("span", { class: "badge info", text: "In progress" }) : localDateTime(t.stopped)),
    el("td", { class: "num", text: formatEnergy(t) }),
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
  setCommandMode("form", presetFor(name, schema));
  // On a narrow window the form is below the buttons.
  if (window.matchMedia("(max-width: 860px)").matches) $("command-title").scrollIntoView({ block: "center" });
}

const nowIso = (plusMs = 0) => new Date(Date.now() + plusMs).toISOString().replace(/\.\d+Z$/, "Z");
const newRequestId = () => Math.floor(Date.now() / 1000);

// Fills in what the CSMS already knows, so most commands can be sent as they open.
function presetFor(name, schema) {
  const { evse, connector } = quickConnector();
  const v16 = selectedVersion === "1.6";
  const active = activeTransaction();
  const known = {
    connectorId: v16 ? evse : connector,
    evseId: evse,
    requestId: newRequestId(),
    remoteStartId: newRequestId(),
    reservationId: 1,
    id: 1,
    idTag: quickTag(),
    idToken: { idToken: quickTag(), type: "Central" },
    transactionId: active && active.id,
    expiryDate: nowIso(3600000),
    expiryDateTime: nowIso(3600000),
    retrieveDate: nowIso(),
    duration: 3600,
    listVersion: 1,
    versionNumber: 1,
    updateType: "Full",
  };
  const special = {
    Reset: { type: v16 ? "Soft" : "OnIdle" },
    ChangeAvailability: v16 ? { type: "Operative" } : { operationalStatus: "Operative" },
    GetBaseReport: { reportBase: "FullInventory" },
    SetChargingProfile: limitMessage({ evse, connector }, 16)[v16 ? 0 : 1],
    RemoteStartTransaction: { connectorId: evse },
    RequestStartTransaction: { evseId: evse },
  };
  const preset = {};
  for (const field of schema.required || []) {
    const type = (schema.properties[field] || {}).type;
    if (known[field] === undefined) continue;
    if ((type === "object") === (typeof known[field] === "object")) preset[field] = known[field];
  }
  return { ...preset, ...special[name] };
}

// Quick actions: the everyday commands, sent with one click to the chosen connector. Each
// entry is [label, message for 1.6, message for 2.0.1, options].

const CONFIRM_MS = 4000;
const LIMIT_PROFILE_ID = 1001;
let quickBusy = false;

const triggerAction = (message) => [
  (c) => ["TriggerMessage", { requestedMessage: message, connectorId: c.evse }],
  (c) => ["TriggerMessage", { requestedMessage: message, evse: { id: c.evse, connectorId: c.connector } }],
];
const triggerBoot = () => ["TriggerMessage", { requestedMessage: "BootNotification" }];
const availabilityAction = (status) => [
  (c) => ["ChangeAvailability", { connectorId: c.evse, type: status }],
  (c) => ["ChangeAvailability", { operationalStatus: status, evse: { id: c.evse, connectorId: c.connector } }],
];
const quickTag = () => (settings ? settings.values.default_id_tag : "TEST-TAG");

const QUICK_ACTIONS = [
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
    ["Boot details", triggerBoot, triggerBoot],
  ]],
  ["Restart charger", [
    ["Soft reset", () => ["Reset", { type: "Soft" }], () => ["Reset", { type: "OnIdle" }], { confirm: true }],
    ["Hard reset", () => ["Reset", { type: "Hard" }], () => ["Reset", { type: "Immediate" }], { confirm: true }],
  ]],
];

function startMessage(c) {
  return stationNow.version === "1.6"
    ? ["RemoteStartTransaction", { connectorId: c.evse, idTag: quickTag() }]
    : ["RequestStartTransaction", {
      evseId: c.evse,
      remoteStartId: newRequestId(),
      idToken: { idToken: quickTag(), type: "Central" },
    }];
}

function stopMessage(active) {
  return [stationNow.version === "1.6" ? "RemoteStopTransaction" : "RequestStopTransaction", { transactionId: active.id }];
}

// A default profile that limits every session on the connector, as [1.6, 2.0.1] payloads.
function limitMessage(c, amps) {
  const common = { stackLevel: 0, chargingProfilePurpose: "TxDefaultProfile", chargingProfileKind: "Relative" };
  const schedule = { chargingRateUnit: "A", chargingSchedulePeriod: [{ startPeriod: 0, limit: amps }] };
  return [
    { connectorId: c.evse, csChargingProfiles: { chargingProfileId: LIMIT_PROFILE_ID, ...common, chargingSchedule: schedule } },
    { evseId: c.evse, chargingProfile: { id: LIMIT_PROFILE_ID, ...common, chargingSchedule: [{ id: 1, ...schedule }] } },
  ];
}

function buildQuickActions() {
  $("quick-groups").replaceChildren(...QUICK_ACTIONS.map(([title, actions]) => el("div", { class: "quick-group" },
    el("h3", { text: title }),
    el("div", { class: "toolbar" }, ...actions.map(quickActionButton)))));
}

function quickActionButton([label, build16, build201, options = {}]) {
  const button = el("button", { class: "btn btn-secondary", type: "button", text: label });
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
  renderLive(station, { evse, connector }, now, activeTransaction());
  document.querySelectorAll("#control button, #get-details").forEach((button) => {
    button.disabled = quickBusy || !station.connected;
  });
}

function showQuickResult(tone, text) {
  $("quick-result").className = `quick-result ${tone}`;
  $("quick-result").textContent = text;
}

// Runs one or more commands with the buttons locked. Gives up the screen if the user leaves.
async function whileBusy(work) {
  const id = selectedId;
  const show = (tone, text) => { if (id === selectedId) showQuickResult(tone, text); };
  quickBusy = true;
  updateQuickActions();
  try {
    await work(`/api/stations/${encodeURIComponent(id)}/commands`, show);
  } catch (error) {
    show("bad", "Could not reach the CSMS. Check that its window is still open.");
  }
  quickBusy = false;
  updateQuickActions();
}

function sendQuick(label, action, payload, next = "") {
  return whileBusy(async (path, show) => {
    show("", `${label}: waiting for the charger`);
    const result = await api(path, { action, payload });
    const tone = resultTone(result);
    const parts = [`${label}: ${describeResult(result)}`];
    if (result.problem) parts.push(result.problem);
    else if (tone === "ok" && next) parts.push(next);
    show(tone, parts.join(". "));
  });
}

function toggleCharging() {
  const active = activeTransaction();
  if (active) sendQuick("Stop charging", ...stopMessage(active));
  else {
    const unplugged = $("live-status").textContent === "Available";
    sendQuick("Start charging", ...startMessage(quickConnector()), unplugged ? "Now plug in the car" : "");
  }
}

function setLimit(event) {
  event.preventDefault();
  const amps = Number($("limit-amps").value);
  if ($("limit-amps").value === "" || !(amps >= 0)) {
    showQuickResult("warn", "Type the current limit in amps first.");
    $("limit-amps").focus();
    return;
  }
  const payload = limitMessage(quickConnector(), amps)[stationNow.version === "1.6" ? 0 : 1];
  sendQuick(`Limit ${amps} A`, "SetChargingProfile", payload);
}

function clearLimit() {
  const key = stationNow.version === "1.6" ? "id" : "chargingProfileId";
  sendQuick("Clear limit", "ClearChargingProfile", { [key]: LIMIT_PROFILE_ID });
}

// Boot details, status and configuration in one click.
function getDetails() {
  const v16 = stationNow.version === "1.6";
  const index = v16 ? 0 : 1;
  const steps = [
    ["Boot details", triggerBoot()],
    ["Status", triggerAction("StatusNotification")[index](quickConnector())],
    ["Configuration", readConfigMessage()],
  ];
  return whileBusy(async (path, show) => {
    const refused = [];
    for (const [label, [action, payload]] of steps) {
      show("", `Asking the charger: ${label.toLowerCase()}`);
      const result = await api(path, { action, payload });
      if (resultTone(result) === "bad" || !["Accepted", undefined].includes(answerStatus(result.payload))) {
        refused.push(`${label}: ${describeResult(result)}`);
      }
    }
    if (refused.length) show("warn", `Some details were not given. ${refused.join(". ")}`);
    else show("ok", "The charger accepted all requests. Its details appear here as it sends them.");
  });
}

async function saveTag() {
  const tag = $("charge-tag").value.trim();
  if (!settings || tag === settings.values.default_id_tag) return;
  const result = tag ? await api("/api/settings", { default_id_tag: tag }) : { ok: false };
  if (result.ok) settings.values.default_id_tag = tag;
  else $("charge-tag").value = settings.values.default_id_tag;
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
  // Optional fields stay folded away unless they hold a value or there is nothing else.
  const optional = fields.filter(([name]) => !required.includes(name));
  const main = fields.filter(([name]) => required.includes(name));
  const filledIn = optional.filter(([name]) => value && value[name] !== undefined);
  const folded = optional.filter((field) => !filledIn.includes(field));
  const nodes = [...main, ...filledIn].map(([, field]) => field.node);
  if (folded.length) {
    nodes.push(el("details", { class: "optional", open: !nodes.length },
      el("summary", { text: `Optional fields (${folded.length})` }), ...folded.map(([, field]) => field.node)));
  }
  return {
    node: el("div", {}, ...nodes),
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

// The settings people change most, shown first with a plain name: key -> label.
const COMMON_CONFIG = {
  // 1.6
  HeartbeatInterval: "Heartbeat interval (s)",
  MeterValueSampleInterval: "Send meter values while charging every (s)",
  MeterValuesSampledData: "Readings sent while charging",
  ConnectionTimeOut: "Wait for the car after authorising (s)",
  AuthorizeRemoteTxRequests: "Check the tag on a remote start",
  LocalAuthorizeOffline: "Accept known tags while offline",
  StopTransactionOnEVSideDisconnect: "Stop the session when the car unplugs",
  WebSocketPingInterval: "WebSocket ping interval (s)",
  // 2.0.1
  "OCPPCommCtrlr.HeartbeatInterval": "Heartbeat interval (s)",
  "SampledDataCtrlr.TxUpdatedInterval": "Send meter values while charging every (s)",
  "SampledDataCtrlr.TxUpdatedMeasurands": "Readings sent while charging",
  "TxCtrlr.EVConnectionTimeOut": "Wait for the car after authorising (s)",
  "AuthCtrlr.AuthorizeRemoteStart": "Check the tag on a remote start",
  "TxCtrlr.StopTxOnEVSideDisconnect": "Stop the session when the car unplugs",
  "OCPPCommCtrlr.WebSocketPingInterval": "WebSocket ping interval (s)",
};
const COMMON_ORDER = Object.keys(COMMON_CONFIG);
const configDrafts = new Map(); // key -> value typed but not saved yet
const configNotes = new Map(); // key -> [tone, text] of the last save
const configAsked = new Set(); // connections already read once without being asked
let configBusy = false;

function renderConfig(station) {
  const count = Object.keys(station.config).length;
  $("config-note").textContent = count
    ? `${count} settings, read at ${localTime(station.config_read_at)}. Change a value, then press Enter or Save.`
    : "The settings stored in the charger.";
  $("config-read").textContent = configBusy ? "Reading" : count ? "Read again" : "Read from charger";
  $("config-read").classList.toggle("btn-primary", !count);
  $("config-read").classList.toggle("btn-secondary", Boolean(count));
  $("config-read").disabled = !station.connected || configBusy;
  const json = JSON.stringify([station.config, station.connected]);
  if (json !== lastConfigJson) {
    lastConfigJson = json;
    drawConfigRows();
  }
  autoReadConfig(station);
}

// Opening the tab is the request: the first read needs no click.
function autoReadConfig(station) {
  const key = `${station.id} ${station.connected_at}`;
  if (activeTab !== "config" || !station.connected || Object.keys(station.config).length || configAsked.has(key)) return;
  configAsked.add(key);
  readConfig();
}

function drawConfigRows() {
  if (!stationNow) return;
  const filter = $("config-filter").value.trim().toLowerCase();
  const items = Object.values(stationNow.config)
    .filter((item) => `${item.key} ${COMMON_CONFIG[item.key] || ""}`.toLowerCase().includes(filter))
    .sort((a, b) => a.key.localeCompare(b.key));
  const common = items.filter((item) => COMMON_CONFIG[item.key])
    .sort((a, b) => COMMON_ORDER.indexOf(a.key) - COMMON_ORDER.indexOf(b.key));
  const other = items.filter((item) => !COMMON_CONFIG[item.key]);
  $("no-config").hidden = items.length > 0;
  $("no-config").textContent = emptyConfigText();
  const heading = (text) => el("tr", { class: "group-row" }, el("th", { colSpan: 3, text }));
  $("config-rows").replaceChildren(
    ...(common.length ? [heading("Most used"), ...common.map(configRow)] : []),
    ...(other.length ? [heading(common.length ? "All others" : "All settings"), ...other.map(configRow)] : []),
  );
}

function emptyConfigText() {
  if (Object.keys(stationNow.config).length) return "Nothing matches the filter";
  if (!stationNow.connected) return "Connect the charger to read its settings";
  return configBusy ? "Reading from the charger" : "Nothing read yet";
}

function configRow(item) {
  const label = COMMON_CONFIG[item.key];
  const name = el("td", {}, label ? el("div", { class: "config-label", text: label }) : null,
    el("div", { class: label ? "config-key" : "", text: item.key }));
  if (item.readonly) {
    return el("tr", {}, name, el("td", { text: item.value ?? "" }), el("td", { class: "meta", text: "Read only" }));
  }
  const current = item.value ?? "";
  const input = configInput(item.key, current);
  input.value = configDrafts.has(item.key) ? configDrafts.get(item.key) : current;
  const save = el("button", { class: "btn btn-secondary btn-small", type: "button", text: "Save" });
  const note = el("span", { class: "config-result", role: "status" });
  const [tone, text] = configNotes.get(item.key) || ["", ""];
  note.className = `config-result ${tone}`;
  note.textContent = text;
  const sync = () => {
    const changed = input.value !== current;
    if (changed) configDrafts.set(item.key, input.value);
    else configDrafts.delete(item.key);
    save.disabled = !changed || !stationNow.connected;
    save.classList.toggle("btn-primary", !save.disabled);
    save.classList.toggle("btn-secondary", save.disabled);
  };
  const send = async () => {
    if (save.disabled) return;
    save.disabled = true;
    save.textContent = "Saving";
    const id = selectedId;
    let outcome = ["bad", "Could not reach the CSMS"];
    try {
      const [action, payload] = configWrite(item, input.value);
      const result = await api(stationPath("/commands"), { action, payload });
      const status = answerStatus(result.payload);
      const saved = result.outcome === "result" && ["Accepted", "RebootRequired"].includes(status);
      outcome = saved && status === "Accepted" ? ["ok", "Saved"] : [saved ? "warn" : "bad", result.outcome === "result" ? describeStatus(result) : describeResult(result)];
      if (saved) configDrafts.delete(item.key);
    } catch (error) {
      // The text above already says so.
    }
    if (id !== selectedId) return;
    configNotes.set(item.key, outcome);
    lastStationJson = ""; // read the saved value back from the CSMS, then draw the row again
    lastConfigJson = "";
    poll();
  };
  input.addEventListener("input", sync);
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") send(); });
  save.addEventListener("click", send);
  sync();
  return el("tr", {}, name, el("td", {}, input), el("td", { class: "config-action" }, save, note));
}

// true/false settings get a list in the charger's own spelling, so nothing can be mistyped.
function configInput(key, current) {
  const spelling = [["true", "false"], ["True", "False"], ["TRUE", "FALSE"]].find((pair) => pair.includes(current));
  if (!spelling) return el("input", { class: "config-value", ariaLabel: key, spellcheck: false });
  return el("select", { class: "config-value", ariaLabel: key }, ...spelling.map((value) => el("option", { value, text: value })));
}

function configWrite(item, value) {
  if (stationNow.version === "1.6") return ["ChangeConfiguration", { key: item.key, value }];
  const entry = { attributeValue: value, component: item.component, variable: item.variable };
  if (item.attribute_type !== "Actual") entry.attributeType = item.attribute_type;
  return ["SetVariables", { setVariableData: [entry] }];
}

function readConfigMessage() {
  return stationNow.version === "1.6"
    ? ["GetConfiguration", {}]
    : ["GetBaseReport", { requestId: newRequestId(), reportBase: "FullInventory" }];
}

async function readConfig() {
  const [action, payload] = readConfigMessage();
  const path = stationPath("/commands");
  configBusy = true;
  renderConfig(stationNow);
  drawConfigRows();
  try {
    const result = await api(path, { action, payload });
    if (resultTone(result) !== "ok") toast(`Reading the configuration: ${describeResult(result)}`);
  } catch (error) {
    toast("Could not reach the CSMS");
  }
  configBusy = false;
  configNotes.clear();
  if (stationNow) {
    renderConfig(stationNow);
    drawConfigRows();
  }
  poll();
}

// Messages

function directionLabel(frame) {
  if (frame.dir === "rx") return { text: "From charger", cls: "rx" };
  if (frame.dir === "tx") return { text: "To charger", cls: "tx" };
  return { text: "", cls: "" };
}

function frameMatches(frame, filter, problemsOnly) {
  if (problemsOnly && !frame.problem) return false;
  if (!filter) return true;
  return [frame.action, frame.summary, frame.raw, frame.type]
    .some((part) => (part || "").toLowerCase().includes(filter));
}

function renderMessages() {
  if (activeTab !== "messages") return; // drawn when the tab opens
  const filter = $("message-filter").value.trim().toLowerCase();
  const problemsOnly = $("problems-only").checked;
  const visible = frames.filter((frame) => frameMatches(frame, filter, problemsOnly)).reverse();
  const rows = [];
  for (const frame of visible.slice(0, MAX_ROWS)) {
    rows.push(messageRow(frame));
    if (expanded.has(frame.seq)) rows.push(rawRow(frame));
  }
  const wrap = $("message-wrap");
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
  const copy = el("button", { class: "btn btn-secondary btn-small", type: "button" }, icon("copy"), el("span", { text: "Copy" }));
  copy.addEventListener("click", () => copyText(frame.raw, copy));
  return el("tr", { class: "raw-row" }, el("td", { colSpan: 6 }, copy, el("pre", { text })));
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

// Where chargers can connect from [B5-003]: red when every network is open, amber when any
// charger ID is accepted or the bench adapter can't be used.
function renderListenWarnings(server) {
  $("network-banner").hidden = !server.all_networks && !server.bind_problem;
  $("network-banner").textContent = server.all_networks
    ? "Listening on ALL networks: any device on any network this PC is on can reach the CSMS. Untick 'Allow all networks' in Settings when the test is done."
    : `Chargers on this PC's own networks (Wi-Fi, LAN, hotspot) can't connect: ${server.bind_problem || ""} `
      + "Chargers on a SIM are not affected: they use the public address. To use the bench network, "
      + "turn the hotspot or adapter on, or choose another adapter in Rootline's settings, then restart the CSMS.";
  const anyId = server.accept_any_id || !(server.allowed_ids || []).length;
  $("any-id-banner").hidden = !anyId;
  $("any-id-banner").textContent = server.accept_any_id
    ? "Any charger ID is accepted (lab use). Add the chargers under test in Settings to refuse the rest."
    : "No charger IDs are allowed yet, so every charger is refused. Add the chargers under test in Settings.";
}

async function loadSettings() {
  settings = await api("/api/settings");
  $("charge-tag").value = settings.values.default_id_tag;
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
  const net = settings.network;
  const adapters = net.adapters.map((a) => new Option(a.label, a.ip));
  if (net.adapter_ip && !net.adapters.some((a) => a.ip === net.adapter_ip)) {
    adapters.push(new Option(`${net.adapter_ip} (not on this PC now)`, net.adapter_ip));
  }
  $("set-adapter").replaceChildren(new Option("- choose -", ""), ...adapters);
  $("set-adapter").value = net.adapter_ip || "";
  $("set-allow_all").checked = net.allow_all;
  $("allow-all-warning").hidden = !net.allow_all;
  $("set-allowed_ids").value = values.allowed_ids.join(", ");
  $("set-accept_any_id").checked = values.accept_any_id;
  $("set-require_password").checked = values.require_password;
  $("password-field").hidden = !values.require_password;
  $("set-password").value = "";
  $("set-password").placeholder = settings.has_password ? "unchanged" : "required";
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
    allowed_ids: $("set-allowed_ids").value.split(",").map((id) => id.trim()).filter(Boolean),
    accept_any_id: $("set-accept_any_id").checked,
    require_password: $("set-require_password").checked,
  };
  if ($("set-password").value) values.password = $("set-password").value;
  const net = settings.network;
  const adapterIp = $("set-adapter").value || null;
  const allowAll = $("set-allow_all").checked;
  if (adapterIp !== (net.adapter_ip || null) || allowAll !== net.allow_all) {
    const saved = await api("/api/network-settings", { adapter_ip: adapterIp, allow_all: allowAll });
    if (!saved.ok) {
      $("settings-error").textContent = saved.error;
      $("settings-error").hidden = false;
      return;
    }
  }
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
    document.querySelectorAll(".tab").forEach((other) => {
      other.classList.toggle("active", other === tab);
      other.setAttribute("aria-selected", String(other === tab));
    });
    for (const name of ["overview", "commands", "config", "messages"]) {
      $(`tab-${name}`).hidden = name !== activeTab;
    }
    if (activeTab === "messages") renderMessages();
    if (activeTab === "config" && stationNow) autoReadConfig(stationNow);
  });
});

$("open-connect").addEventListener("click", showConnect);
$("public-pill").addEventListener("click", () => { connectMode = "sim"; showConnect(); rerenderConnect(); });
document.querySelectorAll("#connect-mode button").forEach((button) => {
  button.addEventListener("click", () => { connectMode = button.dataset.mode; remember("csms.connectMode", connectMode); rerenderConnect(); });
});
$("charger-id").value = recall(CHARGER_ID_KEY) || "";
$("charger-id").addEventListener("input", () => {
  remember(CHARGER_ID_KEY, $("charger-id").value.trim());
  showPublicError("");
  rerenderConnect();
});
$("charger-host").addEventListener("change", () => {
  remember(HOST_KEY, $("charger-host").value);
  rerenderConnect();
});
$("copy-url").addEventListener("click", () => copyText($("charger-url").textContent, $("copy-url")));
$("public-start").addEventListener("click", startPublic);
$("public-allow").addEventListener("click", allowPublicId);
$("public-stop").addEventListener("click", stopPublic);
$("net-test").addEventListener("click", testPublic);
$("ble-scan").addEventListener("click", bleScan);
$("ble-setup").addEventListener("click", bleSetup);
$("ble-reread").addEventListener("click", bleReread);
$("ble-write").addEventListener("click", () => bleWrite());
$("ble-disconnect").addEventListener("click", bleDisconnect);

$("open-network").addEventListener("click", showNetwork);
$("net-filter").addEventListener("input", renderNetwork);
$("net-problems-only").addEventListener("change", renderNetwork);
$("net-clear").addEventListener("click", async () => {
  await api("/api/network/clear", {});
  netEvents = [];
  renderNetwork();
});

$("charge-toggle").addEventListener("click", toggleCharging);
$("charge-tag").addEventListener("change", saveTag);
$("quick-connector").addEventListener("change", updateQuickActions);
$("limit-form").addEventListener("submit", setLimit);
$("limit-clear").addEventListener("click", clearLimit);
$("get-details").addEventListener("click", getDetails);
$("forget").addEventListener("click", async () => {
  const result = await api(stationPath("/forget"), {});
  if (!result.ok) toast(result.error);
  else poll();
});

document.querySelectorAll("#command-mode button").forEach((button) => {
  button.addEventListener("click", () => switchCommandMode(button.dataset.mode));
});
$("command-filter").addEventListener("input", renderCommandList);
$("command-filter").addEventListener("keydown", (event) => {
  const first = document.querySelector("#command-list .command-button");
  if (event.key === "Enter" && first) chooseCommand(first.dataset.command);
});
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
for (const id of ["open-logs", "net-open-logs"]) {
  $(id).addEventListener("click", async () => {
    const station = id === "open-logs" && selectedId ? { station: selectedId } : {};
    const result = await api("/api/logs/open", station);
    if (!result.ok) toast(result.fix ? `${result.error} ${result.fix}` : result.error);
  });
}
$("pick-data-root").addEventListener("click", async () => {
  const result = await api("/api/data-root/pick", {});
  toast(result.ok ? `Data folder: ${result.data_root}` : result.error);
  poll();
});

$("open-settings").addEventListener("click", openSettings);
$("settings-cancel").addEventListener("click", () => $("settings-dialog").close());
$("settings-save").addEventListener("click", saveSettings);
$("set-allow_all").addEventListener("change", () => { $("allow-all-warning").hidden = !$("set-allow_all").checked; });
$("set-require_password").addEventListener("change", () => { $("password-field").hidden = !$("set-require_password").checked; });
$("add-tag").addEventListener("click", () => $("tag-rows").append(tagRow()));

loadSettings().catch(() => {});
window.addEventListener("DOMContentLoaded", () => { // once oca.js is loaded too
  poll();
  setInterval(poll, POLL_MS);
});
