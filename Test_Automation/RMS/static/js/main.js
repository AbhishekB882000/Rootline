"use strict";
// Startup, the WebSocket, and the session state that the buttons follow.

function setLed(state, text) {
  $("led").className = `led ${state}`;
  $("status-text").textContent = text;
}

function setActive(active) {
  RMS.active = active;
  for (const id of ["btn-auto", "btn-rc", "btn-aa", "btn-fbro", "btn-stop", "btn-trig-status", "btn-req-sysinfo"]) {
    $(id).disabled = !active;
  }
  $("fi-session").textContent = active ? "active" : "inactive";
  refreshStartButton();
  Decoder.drawCfgToolbar();
  if (!active) {
    RMS.session = null;
    RMS.startedAt = null;
    $("fi-client").hidden = true;
    $("fi-upt").textContent = "";
    setLed("", "IDLE");
    ["rc-overlay", "aa-overlay"].forEach(closeOverlay);
  }
}

async function loadSessionConfig() {
  const config = await api("/api/session-config");
  if (config.client_id) {
    RMS.session = config;
    $("fi-client").hidden = false;
    $("fi-client-id").textContent = config.client_id;
    $("br-log").value = config.session_dir || "";
  }
}

function handleMessage(message) {
  switch (message.type) {
    case "log":
      if (message.topic) {
        if (message.packet) message.packet.raw_payload = message.payload;
        RMS.packets += 1;
        updateCounts();
        addLogLine("mqtt", message.line, message.ts, { topic: message.topic, payload: message.payload, packet: message.packet });
        SettingsConfig.rememberPacket(message.packet);
        Decoder.onPacket(message.packet, message.ts);
        if (!$("led").classList.contains("conn")) setLed("conn", "LIVE");
      } else {
        addLogLine("sys", message.line, message.ts);
        if (message.subscribed) setLed("conn", "LIVE");
      }
      break;
    case "error":
      addLogLine("err", message.line, message.ts);
      if (RMS.active) setLed("err", "ERROR");
      break;
    case "started":
      RMS.startedAt = Date.now();
      setActive(true);
      setLed("connecting", "CONNECTING");
      loadSessionConfig();
      addLogLine("sys", `Session started (pid ${message.pid})`, message.ts);
      break;
    case "stopped":
      setActive(false);
      $("reconnect-banner").hidden = true;
      addLogLine("sys", "Session stopped", "");
      break;
    case "reconnecting":
      $("reconnect-banner").textContent = message.msg;
      $("reconnect-banner").hidden = false;
      setLed("connecting", "RECONNECTING");
      addLogLine("sys", message.msg, message.ts);
      break;
    case "reconnected":
      $("reconnect-banner").hidden = true;
      setLed("connecting", "CONNECTING");
      addLogLine("sys", message.msg, message.ts);
      break;
    case "published":
      addLogLine("sys", `Published to ${message.topic}`, message.ts);
      break;
    case "automation":
      Automation.apply(message.state);
      break;
    case "brownout":
      Brownout.apply(message.state);
      break;
    default:
      break;
  }
}

let socketRetry = 1000;

function connectSocket() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws/logs`);
  socket.addEventListener("open", () => {
    socketRetry = 1000;
    syncStatus();
  });
  socket.addEventListener("message", (event) => {
    try {
      handleMessage(JSON.parse(event.data));
    } catch (error) {
      console.warn("Could not handle a message", error);
    }
  });
  socket.addEventListener("close", () => {
    setTimeout(connectSocket, socketRetry);
    socketRetry = Math.min(socketRetry * 2, 10000);
  });
}

// A page opened or reloaded mid-session picks up where things are.
async function syncStatus() {
  try {
    const status = await api("/api/status");
    if (status.active && !RMS.active) {
      await loadSessionConfig();
      setActive(true);
      setLed("conn", "LIVE");
    } else if (!status.active && RMS.active) {
      setActive(false);
    }
    $("fi-upt").textContent = status.uptime ? `Uptime ${status.uptime}` : "";
    if (status.notice) toast("Power plan", status.notice, "s");
    if (status.log_error && !RMS.loggingFailed) toast("LOGGING FAILED", status.log_error, "e");
    RMS.loggingFailed = Boolean(status.log_error);
    if (status.active && $("led").classList.contains("conn")) {
      $("status-text").textContent = `LIVE — ${status.uptime}`;
    }
  } catch (error) {
    setLed("err", "SERVER NOT RESPONDING");
  }
}

async function loadFieldMap() {
  try {
    RMS.fieldMap = await api("/api/field-map");
    const count = Object.keys(RMS.fieldMap.fields).length;
    $("fi-fields").textContent = RMS.fieldMap.workbook
      ? `${count} parameters from ${RMS.fieldMap.workbook}`
      : `${count} named parameters`;
  } catch (error) {
    toast("Field map", error.message, "e");
  }
}

function init() {
  initLog();
  Decoder.init();
  initSetup();
  SettingsConfig.init();
  initCommands();
  Automation.init();
  Brownout.init();
  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => closeOverlay(button.dataset.close));
  });
  $("btn-stop").addEventListener("click", async () => {
    await stopSession();
    refreshStartButton();
  });
  loadFieldMap();
  connectSocket();
  syncStatus();
  setInterval(syncStatus, 1000);
}

init();
