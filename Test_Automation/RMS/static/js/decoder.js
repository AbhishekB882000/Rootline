"use strict";
// The packet decoder panel. Decoding happens on the server, in one place.

const TAB_CATEGORY = { status: "status", sysinfo: "sysinfo", settings: "settings", auth: "auth" };
const SET_CONF_TIMEOUT_MS = 30000;
const CFG_REQUEST = JSON.stringify({ cfgs: [] });
const CONF_TEXT = { inferred: ["conf-inf", "~", "Inferred parameter"], excel: null, confirmed: null, unknown: ["conf-unk", "?", "Unknown parameter"] };

const Decoder = {
  tab: "status",
  latest: {},
  times: {},
  shown: null,
  edits: {},
  cfgSteps: { "cfg.req": "", "cfg.conf": "", "set.req": "", "set.conf": "" },
  setTimer: null,
  pendingSet: null,
  setSending: null,

  onPacket(packet, ts) {
    if (!packet) return;
    const info = packet.topic_info;
    const category = info.category;
    this.shown = packet;
    if (Object.values(TAB_CATEGORY).includes(category)) {
      this.latest[category] = packet;
      this.times[category] = ts;
      if (category === "settings") this.markCfg("cfg.conf", "done");
    }
    if (category === "set_conf") this.onSetConf(packet);
    if (info.msg_type === "ctrl.conf" || info.msg_type === "set.conf") onCommandAnswer(packet);
    if (info.msg_type === "cfg.req") this.markCfg("cfg.req", "done");
    // Typing into the edit table isn't disturbed by the next status packet.
    const editing = this.tab === "settings" && Object.keys(this.edits).length > 0;
    if (!editing && (TAB_CATEGORY[this.tab] === category || this.tab === "alarms" || this.tab === "validate")) this.render();
  },

  showPacket(packet, ts) {
    if (!packet) return;
    const category = packet.topic_info.category;
    const tab = Object.keys(TAB_CATEGORY).find((name) => TAB_CATEGORY[name] === category);
    if (tab) {
      this.latest[category] = packet;
      this.times[category] = ts;
      this.selectTab(tab);
    } else {
      this.shown = packet;
      this.times.other = ts;
      this.renderRaw(packet, ts);
    }
    $("dec-panel").hidden = false;
    $("dec-resize").hidden = false;
    $("btn-show-decoder").hidden = true;
  },

  selectTab(tab) {
    this.tab = tab;
    document.querySelectorAll(".dec-tab").forEach((node) => node.classList.toggle("on", node.dataset.tab === tab));
    $("status-bar").hidden = tab !== "status";
    $("sysinfo-bar").hidden = tab !== "sysinfo";
    $("cfg-toolbar").hidden = tab !== "settings";
    this.render();
  },

  render() {
    if (this.tab === "alarms") this.renderAlarms();
    else if (this.tab === "validate") this.renderValidate();
    else this.renderCategory(TAB_CATEGORY[this.tab]);
  },

  setMeta(packet, ts) {
    const type = $("dec-ptype");
    if (!packet) {
      type.textContent = "NO PACKET";
      type.style.backgroundColor = "";
      $("dec-pts").textContent = "";
      $("dec-topic").textContent = "";
      $("dec-warns").hidden = true;
      $("dec-valid").hidden = true;
      return;
    }
    const info = packet.topic_info;
    type.textContent = (info.msg_type || "UNKNOWN").toUpperCase();
    type.style.backgroundColor = info.color;
    $("dec-pts").textContent = ts || "";
    $("dec-topic").textContent = packet.topic;
    const warnings = packet.warnings.length;
    $("dec-warns").hidden = !warnings;
    $("dec-warns").textContent = `${warnings} warning${warnings === 1 ? "" : "s"}`;
    const badge = $("dec-valid");
    const [word, cls] = this.verdict(packet);
    badge.hidden = false;
    badge.textContent = word;
    badge.className = `val-badge ${cls}`;
  },

  verdict(packet) {
    if (packet.errors.length) return ["FAIL", "fail"];
    if (packet.warnings.length || !packet.validation.lossless) return ["WARN", "warn"];
    return ["PASS", "pass"];
  },

  renderCategory(category) {
    const packet = this.latest[category];
    this.setMeta(packet, this.times[category]);
    if (category === "settings") this.drawCfgToolbar();
    const body = $("dec-body");
    if (!packet) {
      body.replaceChildren(el("div", { class: "dec-empty", text: "No packet of this type yet" }));
      return;
    }
    body.replaceChildren(...this.packetNodes(packet, category === "settings"));
  },

  renderRaw(packet, ts) {
    this.setMeta(packet, ts);
    $("dec-body").replaceChildren(...this.packetNodes(packet, false));
  },

  packetNodes(packet, editable) {
    const nodes = [];
    for (const message of packet.errors) nodes.push(el("p", { class: "notice", text: message }));
    if (!packet.fields.length && !packet.errors.length) {
      nodes.push(el("div", { class: "dec-empty", text: "This packet has no fields" }));
    }
    for (const [section, fields] of Object.entries(packet.sections)) {
      nodes.push(el("div", { class: "dec-sec-hdr", text: section }), this.table(fields, editable));
    }
    return nodes;
  },

  table(fields, editable) {
    const columns = ["Key", "Parameter", "Value", "Unit", ""];
    if (editable) columns.splice(3, 0, "New value");
    return el("table", { class: "dec-table" },
      el("thead", {}, el("tr", {}, ...columns.map((name) => el("th", { text: name })))),
      el("tbody", {}, ...fields.map((field) => this.row(field, editable))));
  },

  row(field, editable) {
    const classes = [];
    if (field.status === "warn") classes.push("row-warn");
    if (field.status === "oor") classes.push("row-oor");
    if (field.confidence === "unknown") classes.push("row-unknown");
    if (editable && field.key in this.edits) classes.push("row-modified");
    const conf = CONF_TEXT[field.confidence];
    const icon = { ok: "✓", warn: "⚠", oor: "✗" }[field.status];
    const name = el("td", { class: "dec-name" }, field.name,
      conf ? el("span", { class: conf[0], text: conf[1], title: conf[2] }) : null);
    const range = field.min !== null || field.max !== null ? `Range: ${field.min ?? "–"} to ${field.max ?? "–"}` : "";
    const cells = [
      el("td", { class: "dec-key", text: field.key }),
      name,
      el("td", { class: `dec-val${field.is_enum ? " enum" : ""}`, text: field.displayed, title: field.is_enum ? `Raw: ${field.value}` : range }),
    ];
    if (editable) cells.push(el("td", {}, this.editor(field)));
    cells.push(
      el("td", { class: "dec-unit", text: field.unit }),
      el("td", { class: `dec-status ${field.status}`, text: icon }));
    return el("tr", { class: classes.join(" ") }, ...cells);
  },

  editor(field) {
    if (field.read_only) return el("span", { class: "ec-readonly", text: "Read only" });
    const current = field.key in this.edits ? this.edits[field.key] : field.value;
    if (field.enum) {
      const select = el("select", { class: "ec-select", ariaLabel: `New value for ${field.name}` },
        ...Object.entries(field.enum).map(([value, label]) => el("option", { value, text: label })));
      select.value = String(current);
      select.addEventListener("change", () => this.setEdit(field, Number(select.value)));
      return select;
    }
    const numeric = typeof field.value === "number";
    const input = el("input", {
      class: numeric ? "ec-num" : "ec-text",
      type: numeric ? "number" : "text",
      step: "any",
      value: current ?? "",
      ariaLabel: `New value for ${field.name}`,
    });
    input.addEventListener("change", () => {
      this.setEdit(field, numeric ? Number(input.value) : input.value);
    });
    return input;
  },

  setEdit(field, value) {
    if (value === field.value) delete this.edits[field.key];
    else this.edits[field.key] = value;
    this.render();
  },

  drawCfgToolbar() {
    const count = Object.keys(this.edits).length;
    const hasPacket = Boolean(this.latest.settings);
    $("cfg-state").textContent = count ? "EDITING" : "VIEWING";
    $("cfg-pending").hidden = !count;
    $("cfg-pending").textContent = `${count} pending`;
    $("cfg-discard").disabled = !count;
    $("cfg-send").disabled = !count || !RMS.active || !hasPacket;
    $("cfg-request").disabled = !RMS.active;
    const progress = $("cfg-progress");
    progress.hidden = !Object.values(this.cfgSteps).some(Boolean);
    const icons = { done: "✓", active: "⟳", error: "✗", "": "·" };
    progress.replaceChildren(...Object.entries(this.cfgSteps).map(([name, state]) => el("span", { class: `cfg-step ${state}` },
      el("span", { class: "cps-icon", text: icons[state] }), name)));
  },

  markCfg(step, state) {
    this.cfgSteps[step] = state;
    if (this.tab === "settings") this.drawCfgToolbar();
  },

  async requestSettings() {
    try {
      this.cfgSteps = { "cfg.req": "active", "cfg.conf": "active", "set.req": "", "set.conf": "" };
      this.drawCfgToolbar();
      await publish("cfg.req", CFG_REQUEST);
      this.markCfg("cfg.req", "done");
    } catch (error) {
      this.markCfg("cfg.req", "error");
      this.markCfg("cfg.conf", "");
      toast("Could not request settings", error.message, "e");
    }
  },

  async sendChanges() {
    const senderId = crypto.randomUUID();
    const paramVals = Object.entries(this.edits).map(([key, val]) => ({ key, val }));
    this.markCfg("set.req", "active");
    // Before publishing: the charger's answer can arrive before mqttx pub has exited.
    this.markCfg("set.conf", "active");
    this.pendingSet = senderId;
    clearTimeout(this.setTimer);
    this.setTimer = setTimeout(() => {
      this.pendingSet = null;
      this.markCfg("set.conf", "error");
      toast("No set.conf", "The charger did not confirm the changes within 30 s", "e");
    }, SET_CONF_TIMEOUT_MS);
    try {
      this.setSending = publish("set.req", JSON.stringify({ sender_id: senderId, param_vals: paramVals }));
      await this.setSending;
    } catch (error) {
      clearTimeout(this.setTimer);
      this.pendingSet = null;
      this.markCfg("set.req", "error");
      this.markCfg("set.conf", "");
      toast("Changes not sent", error.message, "e");
      return;
    }
    this.markCfg("set.req", "done");
    this.edits = {};
    this.render();
  },

  async onSetConf(packet) {
    // A set.conf for another sender, such as Factory Reset, isn't the answer to this.
    if (!this.pendingSet || packetValue(packet, "sender_id") !== this.pendingSet) return;
    this.pendingSet = null;
    clearTimeout(this.setTimer);
    this.markCfg("set.req", "done");
    const result = packet.fields.find((field) => field.key === "result");
    if (result && Number(result.value) !== 0) {
      this.markCfg("set.conf", "error");
      toast("Changes refused", `set.conf result: ${result.displayed}`, "e");
      return;
    }
    this.markCfg("set.conf", "done");
    const refused = packet.fields.filter((field) => /^(failed_params|upsupported_params)\./.test(field.key));
    if (refused.length) {
      toast("Some changes were refused", refused.map((field) => field.value).join(", "), "w");
    } else {
      toast("Changes accepted", "Reading the settings back", "s");
    }
    try {
      this.markCfg("cfg.req", "active");
      this.markCfg("cfg.conf", "active");
      // The answer can arrive before mqttx pub exits, and only one publish runs at a time.
      await this.setSending;
      await publish("cfg.req", CFG_REQUEST);
      this.markCfg("cfg.req", "done");
    } catch (error) {
      this.markCfg("cfg.req", "error");
      this.markCfg("cfg.conf", "");
      toast("Could not read the settings back", error.message, "e");
    }
  },

  alarmActive(value, byte, bit) {
    const register = Number(value);
    if (value === undefined || value === null || Number.isNaN(register)) return false;
    return Math.floor(register / 2 ** (byte * 8 + bit)) % 2 === 1;
  },

  renderAlarms() {
    const packet = this.latest.status;
    this.setMeta(packet, this.times.status);
    const body = $("dec-body");
    if (!packet) {
      body.replaceChildren(el("div", { class: "dec-empty", text: "No status packet yet" }));
      return;
    }
    const nodes = [];
    for (const [number, key, bits] of [[1, "51.3.1", RMS.fieldMap.alarm1_bits], [2, "51.3.2", RMS.fieldMap.alarm2_bits]]) {
      const value = packetValue(packet, key);
      nodes.push(el("div", { class: "dec-sec-hdr", text: `Alarm Register ${number}` }));
      if (value === undefined) {
        nodes.push(el("p", { class: "notice", text: `This packet has no ${key}, so these bits can't be read.` }));
      }
      nodes.push(el("div", { class: "alarm-grid" }, ...bits.map(([byte, bit, name]) => {
        const active = this.alarmActive(value, byte, bit);
        return el("div", { class: `alarm-item ${active ? "active" : "ok"}` }, el("span", { class: "al-dot" }), name);
      })));
    }
    body.replaceChildren(...nodes);
  },

  validationNodes(packet) {
    const check = packet.validation;
    const [word, cls] = this.verdict(packet);
    const header = el("div", { class: "vr-card-hdr" }, packet.topic_info.label, el("span", { class: `val-badge ${cls}`, text: word }));
    const pipe = el("div", { class: "vr-pipe" }, ...[["Raw", check.total_raw], ["Flattened", check.flattened], ["Decoded", check.decoded], ["Rendered", check.rendered], ["Mapped", check.mapped]]
      .flatMap(([name, value], index) => [index ? " → " : "", el("span", {}, `${name} `, el("b", { text: value }))]));
    const rows = [["Total raw fields", check.total_raw], ["Decoded", check.decoded], ["Mapped", check.mapped], ["Unknown", check.unknown], ["Duplicates", check.duplicates], ["Missing", check.missing]];
    const table = el("table", { class: "vr-table" }, el("tbody", {}, ...rows.map(([name, value]) => el("tr", {}, el("td", { text: name }), el("td", { text: value })))));
    const card = el("div", { class: "vr-card" }, header, pipe, table);
    if (check.unknown_keys.length) {
      card.append(el("div", { class: "vr-list" }, "Unknown keys: ", ...check.unknown_keys.map((key) => el("span", { class: "vr-unknown-key", text: key }))));
    }
    for (const message of packet.warnings) card.append(el("div", { class: "vr-list warn", text: message }));
    for (const message of packet.errors) card.append(el("div", { class: "vr-list fail", text: message }));
    return card;
  },

  renderValidate() {
    const packets = Object.values(this.latest);
    if (this.shown && !packets.includes(this.shown)) packets.unshift(this.shown);
    this.setMeta(this.shown, "");
    $("dec-body").replaceChildren(...(packets.length
      ? packets.map((packet) => this.validationNodes(packet))
      : [el("div", { class: "dec-empty", text: "No packets decoded yet" })]));
  },

  openValidateModal() {
    const packets = Object.values(this.latest);
    if (this.shown && !packets.includes(this.shown)) packets.unshift(this.shown);
    $("val-body").replaceChildren(...packets.map((packet) => this.validationNodes(packet)));
    openOverlay("val-modal");
  },

  // After Settings Config changes, what's on screen is decoded again.
  async refresh() {
    for (const category of Object.keys(this.latest)) {
      const packet = this.latest[category];
      const raw = packet.raw_payload;
      if (raw !== undefined) {
        const fresh = await api("/api/decode", { topic: packet.topic, payload: raw });
        fresh.raw_payload = raw;
        this.latest[category] = fresh;
      }
    }
    this.render();
  },

  init() {
    document.querySelectorAll(".dec-tab").forEach((tab) => tab.addEventListener("click", () => this.selectTab(tab.dataset.tab)));
    $("dec-close").addEventListener("click", () => {
      $("dec-panel").hidden = true;
      $("dec-resize").hidden = true;
      $("btn-show-decoder").hidden = false;
    });
    $("btn-show-decoder").addEventListener("click", () => {
      $("dec-panel").hidden = false;
      $("dec-resize").hidden = false;
      $("btn-show-decoder").hidden = true;
    });
    $("dec-valid").addEventListener("click", () => this.openValidateModal());
    $("btn-trig-status").addEventListener("click", () => sendSimple("trig.stat", "Status trigger sent"));
    $("btn-req-sysinfo").addEventListener("click", () => sendSimple("sysinfo.req", "SysInfo request sent"));
    $("cfg-request").addEventListener("click", () => this.requestSettings());
    $("cfg-discard").addEventListener("click", () => {
      this.edits = {};
      this.render();
    });
    $("cfg-send").addEventListener("click", () => this.sendChanges());

    const handle = $("dec-resize");
    handle.addEventListener("pointerdown", (event) => {
      handle.setPointerCapture(event.pointerId);
      const move = (moved) => {
        const width = Math.min(Math.max(320, window.innerWidth - moved.clientX), window.innerWidth - 620);
        $("dec-panel").style.width = `${width}px`;
      };
      const up = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });
    this.selectTab("status");
  },
};

function packetValue(packet, key) {
  const field = packet.fields.find((candidate) => candidate.key === key);
  return field ? field.value : undefined;
}

async function sendSimple(msgType, done) {
  try {
    await publish(msgType, "{}");
    toast(done, "", "s");
  } catch (error) {
    toast(`${msgType} not sent`, error.message, "e");
  }
}
