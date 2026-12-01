"use strict";
// Remote Commands and Admin Actions, in the formats the original tool sends. Each payload is
// shown and can be changed before it's sent.

const COMMAND_ANSWER_TIMEOUT_MS = 30000;
const FACTORY_RESET_KEY = "52.1.1.1";
const FACTORY_CONFIG_RESTORE = 2;

function controlPayload(type, param) {
  const payload = { sender_id: crypto.randomUUID(), type };
  if (param && param.length) payload.param = param;
  return payload;
}

const control = (name, desc, type, extra = {}) => ({
  name,
  desc,
  type: "ctrl.req",
  params: [],
  build: () => controlPayload(type),
  ...extra,
});
const ftpControl = (name, desc, type) => control(name, desc, type, {
  params: ["ftpPath"],
  build: (p) => controlPayload(type, [p.ftpPath]),
});
const connectorControl = (name, desc, flag) => control(name, desc, 4, {
  params: ["connector"],
  build: (p) => controlPayload(4, [String(p.connector), flag]),
  confirm: `${name}?`,
});

const REMOTE_COMMANDS = [
  control("Soft Reset", "Soft reset the charger", 1, { confirm: "This resets the charger and ends any charging session." }),
  control("Hard Reset", "Hard reset the charger", 2, { confirm: "This hard resets the charger and ends any charging session." }),
  { ...ftpControl("FTP Software Update", "Install firmware from an FTP path", 5), confirm: "This installs firmware on the charger." },
  { ...ftpControl("FTP Certificate Upgrade", "Install a certificate from an FTP path", 7), confirm: "This replaces a certificate on the charger." },
  { name: "Trigger Status", desc: "Request status packet", type: "trig.stat", params: [], build: () => ({}) },
  { name: "Trigger SysInfo", desc: "Request system info packet", type: "sysinfo.req", params: [], build: () => ({}) },
];

const ADMIN_ACTIONS = [
  control("Enable System", "Put the charger in service", 3, { build: () => controlPayload(3, ["1"]) }),
  control("Disable System", "Take the charger out of service", 3, { build: () => controlPayload(3, ["0"]), confirm: "This takes the charger out of service." }),
  connectorControl("Enable Connector", "Put a connector in service", "1"),
  connectorControl("Disable Connector", "Take a connector out of service", "0"),
  ftpControl("FTP Log Upload", "Upload the charger's logs to an FTP path", 6),
  control("Clear Charge Records", "Delete stored charge records", 10, { confirm: "This deletes the charge records on the charger." }),
  control("Clear History Alarm Records", "Delete stored alarm records", 11, { confirm: "This deletes the alarm history on the charger." }),
  control("Clear Authorization Cache", "Clear cached authorizations", 12, { confirm: "This clears the authorization cache on the charger." }),
  control("Clear Local List", "Clear the local authorization list", 13, { confirm: "This clears the local list on the charger." }),
  control("Clear All Charging Profiles", "Delete all charging profiles", 21, { confirm: "This deletes all charging profiles on the charger." }),
  { name: "Request Settings", desc: "Request cfg.conf packet", type: "cfg.req", params: [], build: () => ({ cfgs: [] }) },
  { name: "Request SysInfo", desc: "Request sysinfo.conf packet", type: "sysinfo.req", params: [], build: () => ({}) },
  { name: "Change Config", desc: "Edit and push settings", edit: true, params: [], build: () => null },
  {
    name: "Factory Reset",
    desc: "Restore factory defaults",
    type: "set.req",
    params: [],
    danger: true,
    build: () => ({ sender_id: crypto.randomUUID(), param_vals: [{ key: FACTORY_RESET_KEY, val: FACTORY_CONFIG_RESTORE }] }),
  },
];

const PARAMETERS = {
  connector: { label: "Connector", make: () => el("input", { type: "number", min: 1, value: 1 }), read: (node) => Math.max(1, Math.floor(Number(node.value)) || 1) },
  ftpPath: { label: "FTP file path", required: true, make: () => el("input", { placeholder: "ftp://user:pass@host/path/to/file", spellcheck: false }), read: (node) => node.value.trim() },
};

// The command waiting for its answer. There's one at a time, across both screens.
let pendingCommand = null;

class CommandPanel {
  constructor(prefix, commands) {
    this.prefix = prefix;
    this.commands = commands;
    this.current = null;
    this.inputs = {};
    this.payloadBox = null;
    this.confirmBox = null;
  }

  $(suffix) { return $(`${this.prefix}-${suffix}`); }

  init() {
    this.$("cards").replaceChildren(...this.commands.map((command) => {
      const card = el("button", { class: "cmd-card", type: "button", onclick: () => this.select(command, card) },
        el("span", { class: "cmd-card-name", text: command.name }),
        el("span", { class: "cmd-card-desc", text: command.desc }));
      return card;
    }));
    this.$("send").addEventListener("click", () => this.send());
  }

  reset() {
    this.current = null;
    this.$("cards").querySelectorAll(".cmd-card").forEach((card) => card.classList.remove("selected"));
    this.$("params").replaceChildren();
    this.$("status").textContent = "";
    this.$("send").disabled = true;
  }

  select(command, card) {
    this.current = command;
    this.$("cards").querySelectorAll(".cmd-card").forEach((other) => other.classList.toggle("selected", other === card));
    this.$("status").textContent = "";
    const box = el("div", { class: "cmd-params" });
    this.inputs = {};
    this.confirmBox = null;
    for (const name of command.params) {
      const definition = PARAMETERS[name];
      const input = definition.make();
      input.addEventListener("input", () => this.updatePayload());
      this.inputs[name] = input;
      box.append(el("label", { class: "cmd-field" }, definition.label, input));
    }
    if (command.edit) {
      box.append(el("p", { class: "meta", text: "Opens the Settings tab and asks the charger for its settings. Edit values there, then click Send Changes." }));
      this.payloadBox = null;
    } else {
      this.payloadBox = el("textarea", { class: "cmd-payload", rows: 2, spellcheck: false, ariaLabel: "Payload" });
      box.append(el("label", { class: "cmd-field" }, command.type, this.payloadBox));
      if (command.danger) {
        const serial = RMS.session ? RMS.session.serial : "";
        box.append(el("p", { class: "danger-note", text: `This sets ${FACTORY_RESET_KEY} to ${FACTORY_CONFIG_RESTORE}, which the parameter workbook calls Factory Config Restore. The original tool has no such button, so this hasn't been tried on a charger. Type ${serial} to confirm.` }));
        this.confirmBox = el("input", { placeholder: serial, ariaLabel: "Type the serial number to confirm" });
        this.confirmBox.addEventListener("input", () => this.updateSendState());
        box.append(el("label", { class: "cmd-field" }, "Serial number", this.confirmBox));
      }
      this.updatePayload();
    }
    this.$("params").replaceChildren(box);
    this.updateSendState();
  }

  values() {
    const values = {};
    for (const [name, input] of Object.entries(this.inputs)) values[name] = PARAMETERS[name].read(input);
    return values;
  }

  updatePayload() {
    if (this.payloadBox) this.payloadBox.value = JSON.stringify(this.current.build(this.values()));
    this.updateSendState();
  }

  updateSendState() {
    let ready = Boolean(this.current) && RMS.active && !pendingCommand;
    if (this.confirmBox) ready = ready && this.confirmBox.value.trim() === RMS.session.serial;
    for (const [name, input] of Object.entries(this.inputs)) {
      if (PARAMETERS[name].required && !PARAMETERS[name].read(input)) ready = false;
    }
    this.$("send").disabled = !ready;
  }

  async send() {
    const command = this.current;
    if (!command) return;
    if (command.edit) {
      closeOverlay(`${this.prefix}-overlay`);
      Decoder.selectTab("settings");
      Decoder.requestSettings();
      return;
    }
    const text = this.payloadBox.value.trim();
    let payload;
    try {
      payload = JSON.parse(text);
    } catch (error) {
      this.$("status").textContent = "The payload isn't valid JSON";
      return;
    }
    if (command.confirm && !window.confirm(command.confirm)) return;
    this.$("send").disabled = true;
    this.$("status").textContent = "Sending…";
    if (payload.sender_id) this.waitForAnswer(command, payload.sender_id);
    try {
      await publish(command.type, text);
    } catch (error) {
      this.settle();
      this.$("status").textContent = error.message;
      toast(`${command.name} not sent`, error.message, "e");
      this.updatePayload();
      return;
    }
    if (pendingCommand && pendingCommand.senderId === payload.sender_id) {
      this.$("status").textContent = `${command.name} sent. Waiting for the charger's answer…`;
    } else if (!payload.sender_id) {
      this.$("status").textContent = `${command.name} sent at ${new Date().toLocaleTimeString([], { hour12: false })}. Watch the log for the charger's answer.`;
      toast(`${command.name} sent`, "", "s");
      this.updatePayload();
    }
  }

  // Ready for the answer before publishing, because it can arrive before mqttx pub exits.
  waitForAnswer(command, senderId) {
    pendingCommand = {
      panel: this,
      name: command.name,
      senderId,
      sentAt: Date.now(),
      timer: setTimeout(() => {
        this.settle();
        this.$("status").textContent = `${command.name}: no answer within ${COMMAND_ANSWER_TIMEOUT_MS / 1000} s. The charger may be restarting or downloading.`;
        toast(`${command.name}: no answer`, "", "w");
        this.updatePayload();
      }, COMMAND_ANSWER_TIMEOUT_MS),
    };
  }

  settle() {
    if (pendingCommand) clearTimeout(pendingCommand.timer);
    pendingCommand = null;
  }

  onAnswer(accepted, result, seconds) {
    const name = pendingCommand.name;
    this.settle();
    this.$("status").textContent = `${name}: ${result} (${seconds} s)`;
    toast(`${name}: ${result}`, accepted ? "" : "The charger did not accept it", accepted ? "s" : "e");
    if (this.current) this.updatePayload();
  }
}

// A ctrl.conf or set.conf. An answer to someone else's command is left alone.
function onCommandAnswer(packet) {
  if (!pendingCommand || packetValue(packet, "sender_id") !== pendingCommand.senderId) return;
  const result = packet.fields.find((field) => field.key === "result");
  const accepted = !result || Number(result.value) === 0;
  const seconds = ((Date.now() - pendingCommand.sentAt) / 1000).toFixed(1);
  pendingCommand.panel.onAnswer(accepted, result ? result.displayed : "Answered", seconds);
}

const remotePanel = new CommandPanel("rc", REMOTE_COMMANDS);
const adminPanel = new CommandPanel("aa", ADMIN_ACTIONS);

function initCommands() {
  remotePanel.init();
  adminPanel.init();
  $("btn-rc").addEventListener("click", () => {
    remotePanel.reset();
    openOverlay("rc-overlay");
  });
  $("btn-aa").addEventListener("click", () => {
    adminPanel.reset();
    openOverlay("aa-overlay");
  });
}
