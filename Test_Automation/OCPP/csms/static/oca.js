"use strict";
// The OCA tests page (csms/oca). Uses el(), api(), $() and the rest of app.js. As there,
// what a charger sends only reaches the page as text.

const OCA_NEEDS = {
  car: "Car",
  card: "Card",
  power: "Power switch",
  fault: "A fault",
  firmware: "Installs firmware",
  certificate: "Installs a certificate",
  setup: "Values set above",
};
const OCA_LEVELS = { M: "Mandatory", C: "If supported", O: "Optional", "-": "Not listed" };
const OCA_VERDICTS = {
  PASS: ["healthy", "Passed"],
  FAIL: ["critical", "Failed"],
  INCONC: ["warning", "No result"],
  "N/A": ["", "Doesn't apply"],
};
const OCA_STATES = { ok: "OK", fail: "Wrong", warn: "Note", info: "" };
// [name, label, hint]. The names are those of csms/oca/settings.py.
const OCA_MAIN_FIELDS = [
  ["tag1", "ID of card 1", "The card that starts and stops sessions"],
  ["tag2", "ID of card 2", "Any second card"],
  ["password", "Basic auth password", "Only for the password tests. Not saved"],
];
const OCA_MORE_FIELDS = [
  ["connector_id", "Connector to test"],
  ["rate_unit", "Unit of charging limits"],
  ["phases", "Phases"],
  ["stack_level", "Stack level of limits"],
  ["heartbeat", "Heartbeat interval"],
  ["meter_interval", "Meter value interval"],
  ["clock_interval", "Clock-aligned meter interval"],
  ["connection_timeout", "Wait for the car (ConnectionTimeOut)"],
  ["reservation_s", "Reservation time"],
  ["schedule_duration", "Length of a charging schedule"],
  ["deviation", "Allowed time difference"],
  ["meter_deviation", "Allowed difference for meter values"],
  ["transaction_duration", "Watch that nothing starts for"],
  ["message_timeout", "Wait for a message"],
  ["reboot_timeout", "Wait for a restart or file transfer"],
  ["manual_timeout", "Wait for you"],
  ["invalid_tag", "A tag the CSMS refuses"],
  ["parent_tag", "Group (parent) ID"],
  ["upload_url", "Upload address for diagnostics and logs", "ftp:// or http://, on a server you run"],
  ["firmware_url", "Firmware address", "A file the charger may really install"],
  ["bad_firmware_url", "Address of an invalid firmware file"],
  ["signing_certificate", "Firmware signing certificate (PEM)"],
  ["signature", "Firmware signature (Base64)"],
  ["bad_signature", "A wrong firmware signature (Base64)"],
];
const OCA_AREAS = ["signing_certificate", "signature", "bad_signature"];

let ocaId = null; // the charger on the page
let ocaSetup = null;
let ocaState = null;
let ocaShow = "all";
let ocaPicked = new Set();
let ocaOpen = new Set(); // tests with their steps unfolded
let ocaDetails = new Map(); // test -> its full result, as last loaded
let ocaDrawn = "";
let ocaStations = [];
let ocaRead = new Set(); // chargers whose configuration was asked for once
let ocaStarting = false;

// On every page: the badge in the menu, which also says when it is the tester's turn.
function ocaOverview({ stations, oca }) {
  ocaStations = stations.filter((s) => s.version === "1.6");
  const badge = $("oca-badge");
  badge.hidden = !oca;
  if (oca) {
    badge.textContent = oca.your_turn ? "Your turn" : "Running";
    badge.className = `badge ${oca.your_turn ? "warning" : "info"}`;
  }
  document.title = oca && oca.your_turn ? "Your turn: OCPP Test CSMS" : "OCPP Test CSMS";
}

function showOca(id) {
  const wanted = id || selectedId || ocaId || recall(LAST_STATION_KEY);
  selectStation(null);
  showView("oca");
  ocaChoose(wanted);
  poll();
}

function ocaChoose(id) {
  if (id === ocaId) return;
  ocaId = id;
  ocaSetup = null;
  ocaState = null;
  ocaPicked = new Set();
  ocaOpen = new Set();
  ocaDetails = new Map();
  ocaDrawn = "";
}

const ocaPath = (suffix = "") => `/api/oca/${encodeURIComponent(ocaId)}${suffix}`;

async function ocaPoll() {
  const ids = ocaStations.map((s) => s.id);
  if (!ids.includes(ocaId)) ocaChoose(ids[0] || null);
  const select = $("oca-station");
  if ([...select.options].map((o) => o.value).join("\n") !== ids.join("\n")) {
    select.replaceChildren(...ids.map((id) => new Option(id, id)));
  }
  select.hidden = !ids.length;
  if (ocaId) select.value = ocaId;
  $("oca-none").hidden = Boolean(ocaId);
  $("oca-body").hidden = !ocaId || !ocaSetup;
  if (!ocaId) return;
  const id = ocaId;
  if (!ocaSetup) await ocaLoad();
  const state = await api(ocaPath("/state"));
  if (id !== ocaId || !ocaSetup) return;
  const ended = ocaState && ocaState.run && ocaState.run.running && !(state.run && state.run.running);
  ocaState = state;
  if (ended) ocaTellResult(state);
  $("oca-body").hidden = false;
  ocaRenderRun();
  ocaRenderLastTag();
  await ocaRenderTests();
}

async function ocaLoad() {
  const id = ocaId;
  // What the charger supports is in its configuration, so it is read first, once.
  const station = ocaStations.find((s) => s.id === id);
  if (station && station.connected && !ocaRead.has(id)) {
    ocaRead.add(id);
    const found = await api(`/api/stations/${encodeURIComponent(id)}`);
    if (!Object.keys(found.config || {}).length) {
      await api(`/api/stations/${encodeURIComponent(id)}/commands`, { action: "GetConfiguration", payload: {} });
    }
  }
  const setup = await api(ocaPath());
  if (id !== ocaId || setup.ok === false) return;
  const first = !ocaSetup;
  ocaSetup = setup;
  ocaDrawn = "";
  ocaRenderFeatures(first);
  ocaRenderFields(first);
}

// About the charger

function ocaRenderFeatures(first) {
  const { features } = ocaSetup;
  const sources = { read: "Read from the charger", set: "Set by you", default: "Assumed" };
  $("oca-features").replaceChildren(...features.map((feature) => {
    const box = el("input", { type: "checkbox", checked: feature.value });
    box.addEventListener("change", () => ocaSetFeatures({ [feature.key]: box.checked }));
    return el("label", {}, box, el("span", {}, feature.label,
      el("small", { text: [sources[feature.source], feature.number && `PICS ${feature.number}`].filter(Boolean).join(", ") })));
  }));
  const confirmed = features.some((f) => f.source === "set");
  $("oca-about-note").textContent = confirmed ? "" : "Check this once for each charger";
  $("oca-about-ok").hidden = confirmed;
  if (first) $("oca-about").open = !confirmed;
}

async function ocaSetFeatures(chosen) {
  const result = await api(ocaPath("/features"), chosen);
  if (!result.ok) toast(result.error);
  await ocaLoad();
  await ocaRenderTests();
}

async function ocaConfirmFeatures() {
  // Keeps what is shown for the questions the charger can't answer itself.
  const open = ocaSetup.features.filter((f) => f.source === "default");
  await ocaSetFeatures(Object.fromEntries(open.map((f) => [f.key, f.value])));
  $("oca-about").open = false;
}

// Cards and values

function ocaField([name, label, hint]) {
  const { values, limits, has_password: hasPassword } = ocaSetup;
  let input;
  if (name === "rate_unit") {
    input = el("select", {}, ...limits.rate_units.map((unit) => new Option(unit, unit)));
  } else if (limits.numbers[name]) {
    const [min, max] = limits.numbers[name];
    input = el("input", { type: "number", min, max, step: 1 });
  } else if (OCA_AREAS.includes(name)) {
    input = el("textarea", { rows: 3, spellcheck: false, maxLength: limits.texts[name] });
  } else {
    input = el("input", { autocomplete: "off", spellcheck: false, maxLength: limits.texts[name] || 40 });
  }
  input.dataset.field = name;
  if (name === "password") {
    input.type = "password";
    input.autocomplete = "new-password";
    input.placeholder = hasPassword ? "Set until the CSMS closes" : "";
  } else {
    input.value = values[name];
  }
  input.addEventListener("change", () => ocaSaveField(input, label));
  return el("label", { class: "stack" }, label, input, hint ? el("small", { text: hint }) : null);
}

function ocaRenderFields(first) {
  const typing = document.activeElement && document.activeElement.dataset.field;
  if (!typing) {
    $("oca-main-fields").replaceChildren(...OCA_MAIN_FIELDS.map(ocaField));
    $("oca-more-fields").replaceChildren(...OCA_MORE_FIELDS.map(ocaField));
  }
  const { tag1, tag2 } = ocaSetup.values;
  $("oca-values-note").textContent = tag1 && tag2 ? "" : "Card tests need the IDs of two cards";
  if (first) $("oca-values").open = false;
}

async function ocaSaveField(input, label) {
  const name = input.dataset.field;
  const value = ocaSetup.limits.numbers[name] ? Number(input.value) : input.value.trim();
  const result = await api("/api/oca/values", { [name]: value });
  input.setAttribute("aria-invalid", String(!result.ok));
  const range = ocaSetup.limits.numbers[name];
  $("oca-values-error").hidden = result.ok;
  $("oca-values-error").textContent = range
    ? `${label}: enter a whole number from ${range[0]} to ${range[1]}.` : `${label} is too long.`;
  if (!result.ok) return;
  await ocaLoad();
  await ocaRenderTests();
}

// A card tapped on the charger can be taken over, instead of typing its ID.
function ocaRenderLastTag() {
  const tag = ocaState.last_tag;
  for (const name of ["tag1", "tag2"]) {
    const input = document.querySelector(`[data-field="${name}"]`);
    let button = input.parentElement.querySelector("button");
    const useful = tag && tag !== ocaSetup.values.tag1 && tag !== ocaSetup.values.tag2;
    if (!useful) {
      if (button) button.remove();
      continue;
    }
    if (!button) {
      button = el("button", { class: "btn btn-secondary btn-small", type: "button" });
      button.addEventListener("click", (event) => {
        event.preventDefault();
        input.value = button.dataset.tag;
        ocaSaveField(input, "Card");
      });
      input.after(button);
    }
    button.dataset.tag = tag;
    button.textContent = `Use last card: ${tag}`;
  }
}

// The run

function ocaStep(step) {
  return el("li", { class: step.state },
    el("span", { class: "time", text: localTime(step.t) }),
    el("b", { text: OCA_STATES[step.state] }),
    el("span", { text: step.text }));
}

function ocaRenderRun() {
  const { run } = ocaState;
  const running = Boolean(run && run.running);
  $("oca-run").hidden = !running;
  if (!running) return;
  const current = ocaSetup.cases.find((c) => c.id === run.current);
  $("oca-current").textContent = current ? `${current.name} (${current.id})` : "Finishing";
  $("oca-count").textContent = `${run.done.length} of ${run.queue.length} done`;
  $("oca-progress").max = run.queue.length;
  $("oca-progress").value = run.done.length;
  $("oca-stop").disabled = run.stopping;
  $("oca-stop").textContent = run.stopping ? "Stopping" : "Stop";

  const { prompt } = run;
  const box = $("oca-prompt");
  box.hidden = !prompt;
  if (prompt) {
    const text = prompt.waiting ? "Thanks. Waiting for the charger" : prompt.text;
    if ($("oca-prompt-text").textContent !== text) $("oca-prompt-text").textContent = text;
    box.classList.toggle("waiting", prompt.waiting);
    box.dataset.id = prompt.id;
    $("oca-done").hidden = prompt.waiting;
    $("oca-done").textContent = prompt.button;
  }
  const list = $("oca-steps");
  const key = `${run.current} ${(run.steps || []).length}`;
  if (list.dataset.key !== key) {
    list.dataset.key = key;
    list.replaceChildren(...(run.steps || []).map(ocaStep));
    list.scrollTop = list.scrollHeight;
  }
}

async function ocaAnswer(answer) {
  const id = Number($("oca-prompt").dataset.id);
  if (answer === "done") $("oca-done").hidden = true;
  await api("/api/oca/answer", { id, answer });
  poll();
}

function ocaTellResult(state) {
  const { done } = state.run || { done: [] };
  const count = (verdict) => done.filter((id) => state.results[id] && state.results[id].verdict === verdict).length;
  toast(`Tests finished: ${count("PASS")} passed, ${count("FAIL")} failed, ${count("INCONC")} without a result`);
}

async function ocaStart(ids) {
  const cases = ocaSetup.cases.filter((c) => ids.includes(c.id));
  const lasting = cases.filter((c) => c.needs.includes("firmware"));
  if (lasting.length && !window.confirm(`${lasting.length} of these tests install firmware on the charger. Go on?`)) return;
  ocaStarting = true;
  ocaRenderButtons();
  const result = await api(ocaPath("/start"), { cases: ids });
  ocaStarting = false;
  if (!result.ok) toast(result.error);
  else {
    ocaPicked.clear();
    ocaDrawn = "";
    $("oca").scrollIntoView();
  }
  await poll();
  ocaRenderButtons();
}

// The list

const ocaReady = (c) => !c.skip && !c.setup && !c.blocked;
const ocaVerdict = (c) => (ocaState.results[c.id] || {}).verdict;
const ocaOnly = (needs) => ocaSetup.cases
  .filter((c) => ocaReady(c) && c.needs.every((n) => needs.includes(n))).map((c) => c.id);

function ocaVisible() {
  return ocaSetup.cases.filter((c) => {
    if (c.skip) return false;
    if (ocaShow === "failed") return ocaVerdict(c) === "FAIL";
    if (ocaShow === "todo") return ocaVerdict(c) !== "PASS";
    return true;
  });
}

function ocaRenderButtons() {
  const station = ocaStations.find((s) => s.id === ocaId);
  const idle = Boolean(station && station.connected) && !ocaStarting && !(ocaState && ocaState.busy);
  const auto = ocaOnly(["setup"]);
  const all = ocaOnly(["setup", "car", "card", "power"]);
  const picked = [...ocaPicked];
  $("oca-run-auto").textContent = `Run automatic tests (${auto.length})`;
  $("oca-run-all").textContent = `Run all with your help (${all.length})`;
  $("oca-run-picked").textContent = `Run ticked (${picked.length})`;
  $("oca-run-auto").disabled = !idle || !auto.length;
  $("oca-run-all").disabled = !idle || !all.length;
  $("oca-run-picked").disabled = !idle || !picked.length;
  $("oca-about").inert = Boolean(ocaState && ocaState.busy);
  $("oca-values").inert = Boolean(ocaState && ocaState.busy);
}

async function ocaRenderTests() {
  ocaRenderButtons();
  const { results, run } = ocaState;
  const running = run && run.running ? run.current : null;
  const queue = run && run.running ? run.queue.filter((id) => !run.done.includes(id)) : [];
  const key = JSON.stringify([results, running, queue, ocaShow, [...ocaPicked], [...ocaOpen]]);
  if (key === ocaDrawn) return;
  ocaDrawn = key;

  const id = ocaId;
  for (const name of ocaOpen) {
    const ended = (results[name] || {}).ended;
    if (ended && (ocaDetails.get(name) || {}).ended !== ended) {
      const found = await api(ocaPath(`/result/${name}`));
      if (id !== ocaId) return;
      if (found.ok !== false) ocaDetails.set(name, found);
    }
  }

  const apply = ocaSetup.cases.filter((c) => !c.skip);
  const count = (verdict) => apply.filter((c) => ocaVerdict(c) === verdict).length;
  const parts = [`${apply.length} tests apply to this charger`, `${count("PASS")} passed`];
  if (count("FAIL")) parts.push(`${count("FAIL")} failed`);
  if (count("INCONC")) parts.push(`${count("INCONC")} without a result`);
  $("oca-summary").textContent = `${parts.join(", ")}.`;
  const any = Object.keys(results).length > 0;
  $("oca-report").hidden = !any;
  $("oca-report").href = ocaPath("/report");
  $("oca-clear").hidden = !any;

  const visible = ocaVisible();
  const rows = [];
  let group = null;
  for (const c of visible) {
    if (c.group !== group) {
      group = c.group;
      rows.push(el("tr", { class: "group-row" }, el("th", { colSpan: 5, text: group })));
    }
    rows.push(ocaRow(c, running, queue));
    if (ocaOpen.has(c.id)) rows.push(ocaDetailRow(c));
  }
  $("oca-rows").replaceChildren(...rows);
  $("oca-no-rows").hidden = visible.length > 0;

  const left = ocaSetup.cases.filter((c) => c.skip);
  $("oca-left-out").hidden = !left.length;
  $("oca-left-out-title").textContent = `Don't apply to this charger (${left.length})`;
  $("oca-left-out-rows").replaceChildren(...left.map((c) => el("tr", {},
    el("td", {}, c.name, el("div", { class: "oca-id", text: c.id })), el("td", { class: "meta", text: c.skip }))));
}

function ocaRow(c, running, queue) {
  const result = ocaState.results[c.id];
  const box = el("input", {
    type: "checkbox", checked: ocaPicked.has(c.id), disabled: !ocaReady(c), ariaLabel: `Pick ${c.name}`,
  });
  box.addEventListener("change", () => {
    if (box.checked) ocaPicked.add(c.id);
    else ocaPicked.delete(c.id);
    ocaRenderButtons();
  });
  const name = el("button", { class: "oca-name", type: "button", text: c.name });
  name.setAttribute("aria-expanded", String(ocaOpen.has(c.id)));
  name.addEventListener("click", () => {
    if (ocaOpen.has(c.id)) ocaOpen.delete(c.id);
    else ocaOpen.add(c.id);
    ocaRenderTests();
  });
  const why = c.blocked || c.setup;
  const cell = el("td", {}, name, el("div", { class: "oca-id", text: c.id }));
  if (why) cell.append(el("div", { class: "oca-reason soft", text: why }));
  else if (result && result.reason) {
    cell.append(el("div", { class: `oca-reason${result.verdict === "FAIL" ? "" : " soft"}`, text: result.reason }));
  }
  let badge = null;
  if (c.id === running) badge = ["info", "Running"];
  else if (queue.includes(c.id)) badge = ["", "Waiting"];
  else if (result) badge = OCA_VERDICTS[result.verdict];
  return el("tr", {}, el("td", {}, box), cell,
    el("td", { text: c.needs.map((n) => OCA_NEEDS[n]).join(", ") || "Nothing" }),
    el("td", { text: OCA_LEVELS[c.certification] }),
    el("td", {}, badge ? el("span", { class: `badge ${badge[0]}`, text: badge[1] }) : null));
}

function ocaDetailRow(c) {
  const result = ocaDetails.get(c.id);
  return el("tr", { class: "oca-detail" }, el("td", { colSpan: 5 },
    el("p", { text: c.purpose }),
    result && ocaState.results[c.id]
      ? el("ul", { class: "oca-steps" }, ...result.steps.map(ocaStep))
      : el("p", { class: "meta", text: "Not run yet" })));
}

async function ocaClear() {
  if (!window.confirm("Clear all OCA test results of this charger?")) return;
  const result = await api(ocaPath("/clear"), {});
  if (!result.ok) toast(result.error);
  ocaDetails = new Map();
  poll();
}

$("open-oca").addEventListener("click", () => showOca());
$("station-oca").addEventListener("click", () => showOca(selectedId));
$("oca-station").addEventListener("change", () => { ocaChoose($("oca-station").value); poll(); });
$("oca-about-ok").addEventListener("click", ocaConfirmFeatures);
$("oca-run-auto").addEventListener("click", () => ocaStart(ocaOnly(["setup"])));
$("oca-run-all").addEventListener("click", () => ocaStart(ocaOnly(["setup", "car", "card", "power"])));
$("oca-run-picked").addEventListener("click", () => ocaStart([...ocaPicked]));
$("oca-stop").addEventListener("click", async () => { await api("/api/oca/stop", {}); poll(); });
$("oca-done").addEventListener("click", () => ocaAnswer("done"));
$("oca-skip").addEventListener("click", () => ocaAnswer("skip"));
$("oca-clear").addEventListener("click", ocaClear);
$("oca-pick-shown").addEventListener("click", () => {
  ocaPicked = new Set([...ocaPicked, ...ocaVisible().filter(ocaReady).map((c) => c.id)]);
  ocaRenderTests();
});
$("oca-pick-none").addEventListener("click", () => { ocaPicked.clear(); ocaRenderTests(); });
document.querySelectorAll("#oca-filter button").forEach((button) => {
  button.addEventListener("click", () => {
    ocaShow = button.dataset.show;
    document.querySelectorAll("#oca-filter button").forEach((b) => b.classList.toggle("active", b === button));
    ocaRenderTests();
  });
});
