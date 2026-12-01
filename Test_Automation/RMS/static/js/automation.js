"use strict";
// Automation Config and the Connection Verification screen. The run itself is on the
// server, so this only draws what it reports.

const CONFIG_INPUTS = {
  "acfg-online": "online_timeout_sec",
  "acfg-ctrl": "ctrl_conf_timeout_sec",
  "acfg-auth": "auth_timeout_sec",
  "acfg-sysinfo": "sysinfo_timeout_sec",
  "acfg-settings": "settings_timeout_sec",
  "acfg-status": "status_timeout_sec",
  "acfg-statcnt": "status_packet_count",
  "acfg-interval": "status_interval_expected_sec",
  "acfg-tol": "status_interval_tolerance_pct",
  "acfg-runs": "test_run_count",
};

const Automation = {
  state: null,
  config: null,
  elapsedTimer: null,
  promptTimer: null,
  completedShown: false,

  // Config

  async openConfig() {
    try {
      this.config = await api("/api/automation-config");
    } catch (error) {
      toast("Automation Config", error.message, "e");
      return;
    }
    for (const [id, name] of Object.entries(CONFIG_INPUTS)) $(id).value = this.config[name];
    $("acfg-pdfdir").value = this.config.pdf_default_dir;
    $("acfg-error").hidden = true;
    openOverlay("auto-cfg-modal");
  },

  async saveConfig() {
    const values = { pdf_default_dir: $("acfg-pdfdir").value.trim() };
    for (const [id, name] of Object.entries(CONFIG_INPUTS)) values[name] = Number($(id).value);
    const error = $("acfg-error");
    try {
      await api("/api/automation-config", values);
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
      return;
    }
    closeOverlay("auto-cfg-modal");
    toast("Automation config saved", "", "s");
  },

  // Screen

  async open() {
    openOverlay("auto-overlay");
    try {
      const state = await api("/api/automation/state");
      if (state) this.apply(state, true);
      else this.drawReady();
    } catch (error) {
      toast("Automation", error.message, "e");
    }
  },

  drawReady() {
    this.drawSteps([]);
    $("auto-log").replaceChildren();
    this.setPill("READY", "");
    $("auto-run-counter").hidden = true;
    $("auto-start").hidden = false;
    $("auto-cancel").hidden = true;
    $("auto-prog").style.width = "0";
    $("auto-prog-label").textContent = "Ready";
    $("auto-elapsed").textContent = "00:00:00";
    $("auto-offline-dialog").hidden = true;
    $("auto-complete-dialog").hidden = true;
  },

  async start() {
    if (!window.confirm("This reboots the charger through the real broker. Start?")) return;
    this.completedShown = false;
    $("auto-complete-dialog").hidden = true;
    try {
      await api("/api/automation/start", {});
    } catch (error) {
      toast("Automation not started", error.message, "e");
    }
  },

  setPill(text, cls) {
    const pill = $("auto-status-pill");
    pill.textContent = text;
    pill.className = `pill ${cls}`;
  },

  drawSteps(steps) {
    const shown = steps.length ? steps : [
      "Wait for Online|Waiting for AUTH", "Send Reboot|ctrl.req → Remote Reboot", "Wait CTRL.CONF|Confirming reboot", "Wait AUTH|auth.req from device",
      "Wait SYSINFO|sysinfo.conf", "Wait SETTINGS|cfg.conf", "Collect STATUS|N × status packets",
    ].map((text) => {
      const [label, sub] = text.split("|");
      return { label, sub, state: "pending", elapsed: null };
    });
    $("auto-steps-panel").replaceChildren(...shown.map((step, index) => el("div", { class: `auto-step ${step.state === "pending" ? "" : step.state}` },
      el("div", { class: "auto-step-num", text: index + 1 }),
      el("div", {},
        el("div", { class: "auto-step-label", text: step.label }),
        el("div", { class: "auto-step-sub", text: step.sub }),
        step.elapsed !== null ? el("div", { class: "auto-step-elapsed", text: `+${step.elapsed}s` }) : null))));
  },

  apply(state, opening = false) {
    this.state = state;
    this.drawSteps(state.steps);
    const log = $("auto-log");
    const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
    log.replaceChildren(...state.log.map((entry) => el("div", { class: `auto-log-entry ${entry.cls}` },
      el("span", { class: "auto-log-ts", text: entry.ts }),
      el("span", { class: "auto-log-state", text: entry.state }),
      el("span", { class: "auto-log-msg", text: entry.msg }))));
    if (atBottom) log.scrollTop = log.scrollHeight;

    const cls = { RUNNING: "run", PASS: "pass", FAIL: "fail" }[state.status] || "";
    this.setPill(state.status, state.running ? "run" : cls);
    if (state.running) this.setPill("RUNNING", "run");
    $("auto-run-counter").hidden = !state.run;
    $("auto-run-counter").textContent = `Run ${state.run} / ${state.total_runs}`;
    $("auto-start").hidden = state.running;
    $("auto-cancel").hidden = !state.running;

    const done = state.steps.filter((step) => step.state === "done" || step.state === "failed").length;
    const stepShare = done / state.steps.length;
    const overall = state.total_runs ? ((Math.max(state.run, 1) - 1) + stepShare) / state.total_runs : 0;
    $("auto-prog").style.width = `${Math.round((state.running ? overall : 1) * 100)}%`;
    $("auto-prog-label").textContent = state.running ? `Step ${Math.max(state.step, 1)} of ${state.steps.length}` : state.status;

    this.drawPrompt(state);
    this.tickElapsed();
    if (!state.running && !this.completedShown && (!opening || state.verdict)) this.showComplete(state);
  },

  tickElapsed() {
    clearInterval(this.elapsedTimer);
    if (!this.state) return;
    const draw = () => {
      if (!this.state) return;
      const end = this.state.finished_at || Date.now() / 1000;
      $("auto-elapsed").textContent = clockFromSeconds(end - this.state.started_at);
    };
    draw();
    if (this.state.running) this.elapsedTimer = setInterval(draw, 1000);
  },

  drawPrompt(state) {
    const dialog = $("auto-offline-dialog");
    clearInterval(this.promptTimer);
    if (!state.prompt) {
      dialog.hidden = true;
      return;
    }
    if (dialog.hidden) this.promptEnds = Date.now() + state.prompt.seconds * 1000;
    dialog.hidden = false;
    const draw = () => {
      $("auto-offline-count").textContent = Math.max(0, Math.ceil((this.promptEnds - Date.now()) / 1000));
    };
    draw();
    this.promptTimer = setInterval(draw, 500);
  },

  async respond(choice) {
    $("auto-offline-dialog").hidden = true;
    try {
      await api("/api/automation/respond", { choice });
    } catch (error) {
      toast("Automation", error.message, "e");
    }
  },

  showComplete(state) {
    this.completedShown = true;
    const passed = state.verdict === "PASS";
    $("auto-complete-icon").textContent = passed ? "✅" : "❌";
    $("auto-complete-title").textContent = passed ? "Automation Complete" : "Automation Failed";
    const verdict = $("auto-verdict");
    verdict.textContent = state.verdict || "FAIL";
    verdict.className = `pill ${passed ? "pass" : "fail"}`;
    $("auto-summary").textContent = state.summary.join("\n");
    const count = state.report_count;
    $("auto-report").hidden = !count;
    $("auto-report-pick").hidden = count < 2;
    $("auto-report-run").replaceChildren(...Array.from({ length: count }, (_, index) => el("option", { value: index, text: `Run ${index + 1}` })));
    $("auto-report-run").value = Math.max(count - 1, 0);
    $("auto-complete-dialog").hidden = false;
  },

  async generateReport() {
    const index = Number($("auto-report-run").value || 0);
    const button = $("auto-report");
    button.disabled = true;
    try {
      const reportData = await api(`/api/automation/report/${index}`);
      const config = await api("/api/automation-config");
      const result = await api("/api/automation/generate-report", {
        default_filename: `Automation_Test_Report_Run${index + 1}.pdf`,
        pdf_default_dir: config.pdf_default_dir,
        report_data: reportData,
      });
      if (result.ok) toast("Report saved", result.path, "s");
    } catch (error) {
      toast("Report not saved", error.message, "e");
    }
    button.disabled = false;
  },

  init() {
    $("btn-auto-cfg").addEventListener("click", () => this.openConfig());
    $("acfg-save").addEventListener("click", () => this.saveConfig());
    $("btn-auto").addEventListener("click", () => this.open());
    $("auto-start").addEventListener("click", () => this.start());
    $("auto-cancel").addEventListener("click", () => api("/api/automation/cancel", {}).catch(() => {}));
    $("auto-abort").addEventListener("click", () => this.respond("abort"));
    $("auto-wait").addEventListener("click", () => this.respond("wait"));
    $("auto-complete-close").addEventListener("click", () => {
      $("auto-complete-dialog").hidden = true;
    });
    $("auto-report").addEventListener("click", () => this.generateReport());
    this.drawReady();
  },
};
