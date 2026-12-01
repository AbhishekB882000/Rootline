"use strict";
// The connection form and saved profiles.

const FORM = {
  rms_url: "inp-url",
  rms_port: "inp-port",
  mac_address: "inp-mac",
  serial_number: "inp-serial",
  ca_path: "br-ca",
  cert_path: "br-cert",
  key_path: "br-key",
  log_file_path: "br-log",
};

function normalMac() {
  return $("inp-mac").value.trim().replace(/[:\-.]/g, "").toUpperCase();
}

function formValid() {
  const port = Number($("inp-port").value);
  const macOk = /^[0-9A-F]{12}$/.test(normalMac());
  const serialOk = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test($("inp-serial").value.trim());
  const checks = {
    "inp-url": /^[A-Za-z0-9][A-Za-z0-9.-]*$/.test($("inp-url").value.trim()),
    "inp-port": Number.isInteger(port) && port >= 1 && port <= 65535,
    "inp-mac": macOk,
    "inp-serial": serialOk,
    "br-ca": Boolean($("br-ca").value.trim()),
    "br-cert": Boolean($("br-cert").value.trim()),
    "br-key": Boolean($("br-key").value.trim()),
    "br-log": Boolean($("br-log").value.trim()),
  };
  for (const [id, ok] of Object.entries(checks)) {
    const badge = document.querySelector(`.sn[data-for="${id}"]`);
    if (badge) badge.classList.toggle("ok", ok);
    const input = $(id);
    if (id.startsWith("br-")) input.classList.toggle("has", ok);
    else input.classList.toggle("inv", Boolean(input.value.trim()) && !ok);
  }
  $("err-mac").hidden = macOk || !$("inp-mac").value.trim();
  $("err-serial").hidden = serialOk || !$("inp-serial").value.trim();
  const cid = $("cid-box");
  if (macOk && serialOk) {
    cid.textContent = `${$("inp-serial").value.trim()}|${normalMac()}`;
    cid.classList.remove("empty");
  } else {
    cid.textContent = "SERIAL|MAC";
    cid.classList.add("empty");
  }
  $("sn-cid").classList.toggle("ok", macOk && serialOk);
  return Object.values(checks).every(Boolean);
}

function refreshStartButton() {
  const valid = formValid();
  const button = $("btn-start");
  button.classList.toggle("active", RMS.active);
  button.textContent = RMS.active ? "■ Stop Session" : "▶ Start RMS Logging Session";
  button.disabled = !RMS.active && !valid;
}

function formValues() {
  const values = {};
  for (const [name, id] of Object.entries(FORM)) values[name] = $(id).value.trim();
  return values;
}

async function startOrStop() {
  const button = $("btn-start");
  button.disabled = true;
  try {
    if (RMS.active) await stopSession();
    else await api("/api/start", formValues());
  } catch (error) {
    toast("Session not started", error.message, "e");
    setLed("err", "ERROR");
  }
  refreshStartButton();
}

async function stopSession() {
  try {
    await api("/api/stop", {});
  } catch (error) {
    toast("Could not stop", error.message, "e");
  }
}

async function browse(button) {
  const input = $(button.dataset.browse);
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "Waiting…";
  try {
    const { path } = await api("/api/browse-file", {
      title: button.dataset.title,
      filetypes: [["Certificate files", button.dataset.types], ["All files", "*.*"]],
    });
    if (path) input.value = path;
  } catch (error) {
    toast("File dialog", error.message, "e");
  }
  button.disabled = false;
  button.textContent = original;
  refreshStartButton();
}

async function chooseLogFile() {
  const button = $("br-log-btn");
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  const name = `charger_log_${stamp.slice(0, 8)}_${stamp.slice(8)}.txt`;
  button.disabled = true;
  button.textContent = "Waiting…";
  try {
    const { path } = await api("/api/save-file", {
      title: "Save Log File",
      default_name: name,
      filetypes: [["Text files", "*.txt"], ["All files", "*.*"]],
    });
    if (path) $("br-log").value = path;
  } catch (error) {
    toast("File dialog", error.message, "e");
  }
  button.disabled = false;
  button.textContent = "Save As →";
  refreshStartButton();
}

// Profiles

let profileData = {};

async function loadProfiles(selected) {
  try {
    profileData = await api("/api/profiles");
  } catch (error) {
    toast("Profiles", error.message, "e");
    return;
  }
  const names = Object.keys(profileData).sort();
  $("profile-select").replaceChildren(
    el("option", { value: "", text: "— Select Profile —" }),
    ...names.map((name) => el("option", { value: name, text: name })));
  $("profile-select").value = selected && profileData[selected] ? selected : "";
}

function loadProfileIntoForm() {
  const profile = profileData[$("profile-select").value];
  if (!profile) {
    toast("Select a profile first");
    return;
  }
  for (const [name, id] of Object.entries(FORM)) {
    if (name !== "log_file_path") $(id).value = profile[name] ?? "";
  }
  refreshStartButton();
  toast("Profile loaded", "Choose a log file for this session", "s");
}

async function saveProfile() {
  const current = $("profile-select").value;
  const name = (window.prompt("Profile name", current) || "").trim();
  if (!name) return;
  try {
    const { log_file_path: ignored, ...values } = formValues();
    await api("/api/profiles", { name, ...values });
    await loadProfiles(name);
    toast("Profile saved", name, "s");
  } catch (error) {
    toast("Profile not saved", error.message, "e");
  }
}

async function deleteProfile() {
  const name = $("profile-select").value;
  if (!name) {
    toast("Select a profile first");
    return;
  }
  if (!window.confirm(`Delete profile "${name}"?`)) return;
  try {
    await api(`/api/profiles/${encodeURIComponent(name)}`, undefined, "DELETE");
    await loadProfiles();
    toast("Profile deleted", name, "s");
  } catch (error) {
    toast("Profile not deleted", error.message, "e");
  }
}

function initSetup() {
  for (const id of Object.values(FORM)) $(id).addEventListener("input", refreshStartButton);
  $("btn-start").addEventListener("click", startOrStop);
  document.querySelectorAll("[data-browse]").forEach((button) => {
    button.addEventListener("click", () => browse(button));
  });
  $("br-log-btn").addEventListener("click", chooseLogFile);
  $("profile-load").addEventListener("click", loadProfileIntoForm);
  $("profile-save").addEventListener("click", saveProfile);
  $("profile-delete").addEventListener("click", deleteProfile);
  $("setup-form").addEventListener("submit", (event) => event.preventDefault());
  loadProfiles();
  refreshStartButton();
}
