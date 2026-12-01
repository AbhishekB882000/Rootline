"use strict";
// Per-parameter overrides. This is also how to name the keys the field map doesn't know.

const OVERRIDE_DEFAULTS = { displayName: "", description: "", unit: "", min: null, max: null, defaultValue: "", dataType: "", category: "", readOnly: false };

const SettingsConfig = {
  saved: {},
  edits: {},
  closedGroups: new Set(),
  seenValues: {},

  allKeys() {
    const keys = new Set(Object.keys(RMS.fieldMap.fields));
    Object.keys(this.saved).forEach((key) => keys.add(key));
    Object.keys(this.edits).forEach((key) => keys.add(key));
    Object.keys(this.seenValues).forEach((key) => keys.add(key));
    return [...keys].sort(sortKeys);
  },

  rememberPacket(packet) {
    if (!packet) return;
    for (const field of packet.fields) {
      this.seenValues[field.key] = { displayed: field.displayed, section: field.section, name: field.name };
    }
  },

  value(key) {
    return { ...OVERRIDE_DEFAULTS, ...(this.saved[key] || {}), ...(this.edits[key] || {}) };
  },

  isConfigured(key) {
    const merged = this.value(key);
    return Object.keys(OVERRIDE_DEFAULTS).some((name) => merged[name] !== OVERRIDE_DEFAULTS[name]);
  },

  groupOf(key) {
    const seen = this.seenValues[key];
    if (seen) return seen.section;
    const parts = key.split(".");
    const names = RMS.fieldMap;
    for (const depth of [4, 3, 2]) {
      const prefix = parts.slice(0, depth).join(".");
      if (names.fine_sections && names.fine_sections[prefix]) return names.fine_sections[prefix];
      if (names.section_names && names.section_names[prefix]) return names.section_names[prefix];
    }
    return (names.section_names && names.section_names[parts[0]]) || "Other Parameters";
  },

  setEdit(key, name, value) {
    this.edits[key] = { ...(this.edits[key] || {}), [name]: value };
    this.drawSummary();
  },

  input(key, name, type = "text") {
    const current = this.value(key)[name];
    const input = el("input", { type, value: current ?? "", ariaLabel: `${name} for ${key}`, step: type === "number" ? "any" : undefined });
    input.addEventListener("change", () => {
      let value = input.value;
      if (type === "number") value = value === "" ? null : Number(value);
      this.setEdit(key, name, value);
      input.closest("tr").classList.add("mod");
    });
    return el("td", {}, input);
  },

  row(key) {
    const field = RMS.fieldMap.fields[key];
    const seen = this.seenValues[key];
    const typeSelect = el("select", { ariaLabel: `Data type for ${key}` },
      ...[["", "auto"], ["str", "str"], ["float", "float"], ["int", "int"]].map(([value, text]) => el("option", { value, text })));
    typeSelect.value = this.value(key).dataType || "";
    typeSelect.addEventListener("change", () => {
      this.setEdit(key, "dataType", typeSelect.value);
      typeSelect.closest("tr").classList.add("mod");
    });
    const readOnly = el("input", { type: "checkbox", checked: Boolean(this.value(key).readOnly), ariaLabel: `Read only for ${key}` });
    readOnly.addEventListener("change", () => {
      this.setEdit(key, "readOnly", readOnly.checked);
      readOnly.closest("tr").classList.add("mod");
    });
    return el("tr", { class: key in this.edits ? "mod" : "" },
      el("td", { class: "dec-key", text: key }),
      el("td", { text: field ? field.name : "Unknown" }),
      this.input(key, "displayName"),
      this.input(key, "description"),
      this.input(key, "unit"),
      this.input(key, "min", "number"),
      this.input(key, "max", "number"),
      el("td", {}, typeSelect),
      el("td", {}, readOnly),
      el("td", { class: "dec-val", text: seen ? seen.displayed : "" }));
  },

  draw() {
    const filter = $("sc-search").value.trim().toLowerCase();
    const onlyConfigured = $("sc-only-cfg").checked;
    const groups = new Map();
    for (const key of this.allKeys()) {
      const field = RMS.fieldMap.fields[key];
      const name = `${key} ${field ? field.name : ""} ${this.value(key).displayName}`.toLowerCase();
      if (filter && !name.includes(filter)) continue;
      if (onlyConfigured && !this.isConfigured(key)) continue;
      const group = this.groupOf(key);
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(key);
    }
    const columns = ["Key", "Parameter Name", "Display Name", "Description", "Unit", "Min", "Max", "Data Type", "Read Only", "Current Value"];
    $("sc-groups").replaceChildren(...[...groups.entries()].map(([group, keys]) => {
      const box = el("div", { class: `sc-group${this.closedGroups.has(group) ? " closed" : ""}` });
      box.append(
        el("button", {
          class: "sc-group-hdr",
          type: "button",
          onclick: () => {
            box.classList.toggle("closed");
            if (box.classList.contains("closed")) this.closedGroups.add(group);
            else this.closedGroups.delete(group);
          },
        }, el("span", { class: "sc-toggle", text: "▾" }), `${group} (${keys.length})`),
        el("div", { class: "sc-wrap" }, el("table", { class: "sc-table" },
          el("thead", {}, el("tr", {}, ...columns.map((text) => el("th", { text })))),
          el("tbody", {}, ...keys.map((key) => this.row(key))))));
      return box;
    }));
    if (!groups.size) $("sc-groups").append(el("div", { class: "dec-empty", text: "Nothing matches" }));
    this.drawSummary();
  },

  drawSummary() {
    const keys = this.allKeys();
    const configured = keys.filter((key) => this.isConfigured(key)).length;
    const modified = Object.keys(this.edits).length;
    $("sc-summary").replaceChildren(...[["Total Parameters", keys.length], ["Configured", configured], ["Unconfigured", keys.length - configured], ["Modified", modified]]
      .map(([label, value]) => el("span", {}, `${label}: `, el("b", { text: value }))));
    $("sc-modified").hidden = !modified;
    $("sc-modified").textContent = `${modified} modified`;
    $("sc-note").textContent = "Keys from live packets appear here too, and you can name them yourself.";
  },

  async open() {
    try {
      this.saved = await api("/api/settings-config");
    } catch (error) {
      toast("Settings Config", error.message, "e");
      return;
    }
    this.edits = {};
    this.draw();
    openOverlay("sc-overlay");
  },

  async save() {
    const merged = { ...this.saved };
    for (const key of Object.keys(this.edits)) {
      const value = this.value(key);
      const isEmpty = Object.keys(OVERRIDE_DEFAULTS).every((name) => value[name] === OVERRIDE_DEFAULTS[name]);
      if (isEmpty) delete merged[key];
      else merged[key] = value;
    }
    try {
      await api("/api/settings-config", merged);
    } catch (error) {
      toast("Config not saved", error.message, "e");
      return;
    }
    this.saved = merged;
    this.edits = {};
    this.draw();
    toast("Config saved", "New packets use it straight away", "s");
    Decoder.refresh().catch(() => {});
  },

  resetAll() {
    if (!window.confirm("Clear every override? Nothing is saved until you click Save Config.")) return;
    this.edits = {};
    for (const key of Object.keys(this.saved)) this.edits[key] = { ...OVERRIDE_DEFAULTS };
    this.draw();
  },

  init() {
    $("btn-settings").addEventListener("click", () => this.open());
    $("sc-close").addEventListener("click", () => {
      if (Object.keys(this.edits).length && !window.confirm("Discard unsaved changes?")) return;
      closeOverlay("sc-overlay");
    });
    $("sc-search").addEventListener("input", () => this.draw());
    $("sc-only-cfg").addEventListener("change", () => this.draw());
    $("sc-save").addEventListener("click", () => this.save());
    $("sc-reset").addEventListener("click", () => this.resetAll());
  },
};
