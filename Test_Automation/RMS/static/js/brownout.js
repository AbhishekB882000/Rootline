"use strict";
// The Firmware Brownout screen. The run itself is on the server.

const Brownout = {
  state: null,

  addFirmware(url = "", version = "") {
    const list = $("fbro-fw-list");
    const item = el("div", { class: "fbro-fw-item" });
    const urlInput = el("input", { class: "fbro-fw-inp fw-url", value: url, placeholder: "ftp://user:pass@host/path/to/firmware", spellcheck: false, ariaLabel: "OTA URL" });
    const versionInput = el("input", { class: "fbro-fw-inp fw-version", value: version, placeholder: "35.43.0.16", spellcheck: false, ariaLabel: "Expected version" });
    item.append(
      el("div", { class: "fbro-fw-item-title" },
        el("span", { class: "fw-title" }),
        el("button", {
          class: "fbro-fw-remove",
          type: "button",
          text: "×",
          ariaLabel: "Remove firmware",
          onclick: () => {
            item.remove();
            this.renumber();
          },
        })),
      el("div", { class: "fbro-fw-row" }, el("div", { class: "fbro-fw-lbl", text: "OTA URL" }), urlInput),
      el("div", { class: "fbro-fw-row" }, el("div", { class: "fbro-fw-lbl", text: "Expected Version" }), versionInput));
    list.append(item);
    this.renumber();
  },

  renumber() {
    document.querySelectorAll("#fbro-fw-list .fw-title").forEach((title, index) => {
      title.textContent = `FIRMWARE URL ${index + 1}`;
    });
  },

  async open() {
    openOverlay("fbro-overlay");
    try {
      const config = await api("/api/automation-config");
      $("fbro-retries").value = config.fw_retries;
      const state = await api("/api/firmware-brownout/state");
      if (state) this.apply(state);
    } catch (error) {
      toast("Firmware Brownout", error.message, "e");
    }
    if (!$("fbro-fw-list").children.length) this.addFirmware();
  },

  async start() {
    const firmware = [...document.querySelectorAll("#fbro-fw-list .fbro-fw-item")].map((item) => ({
      url: item.querySelector(".fw-url").value.trim(),
      expectedVersion: item.querySelector(".fw-version").value.trim(),
    }));
    if (!window.confirm("This installs firmware on the charger through the real broker. Start?")) return;
    try {
      await api("/api/firmware-brownout/start", {
        firmware_list: firmware,
        cycle_count: Number($("fbro-cycle-count").value),
        fw_retries: Number($("fbro-retries").value),
      });
    } catch (error) {
      toast("Brownout not started", error.message, "e");
    }
  },

  apply(state) {
    this.state = state;
    const running = state.running;
    $("fbro-cycle").textContent = state.cycle ? `${state.cycle} / ${state.cycles}` : "–";
    $("fbro-url").textContent = state.fw_position ? `${state.fw_position} / ${state.fw_total}` : "–";
    $("fbro-result").textContent = running ? "running" : state.status;
    const text = $("fbro-status-text");
    text.textContent = state.text;
    text.className = running ? "" : state.status === "PASS" ? "pass" : "fail";
    $("fbro-start").hidden = running;
    $("fbro-stop").hidden = !running;
    $("fbro-report").hidden = running || !state.report;
    const log = $("fbro-log");
    const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
    log.replaceChildren(...state.events.map((event) => el("div", { class: `auto-log-entry ${event.type}` },
      el("span", { class: "auto-log-ts", text: new Date(event.ts).toLocaleTimeString([], { hour12: false }) }),
      el("span", { class: "auto-log-msg", text: event.msg }))));
    if (atBottom) log.scrollTop = log.scrollHeight;
  },

  async generateReport() {
    const button = $("fbro-report");
    button.disabled = true;
    try {
      const result = await api("/api/firmware-brownout/generate-report", {
        default_filename: "Firmware_Brownout_Report.pdf",
        auto_save: false,
        report_data: this.state.report,
      });
      if (result.ok) toast("Report saved", result.path, "s");
    } catch (error) {
      toast("Report not saved", error.message, "e");
    }
    button.disabled = false;
  },

  init() {
    $("btn-fbro").addEventListener("click", () => this.open());
    $("fbro-add").addEventListener("click", () => this.addFirmware());
    $("fbro-start").addEventListener("click", () => this.start());
    $("fbro-stop").addEventListener("click", () => api("/api/firmware-brownout/stop", {}).catch(() => {}));
    $("fbro-report").addEventListener("click", () => this.generateReport());
  },
};
