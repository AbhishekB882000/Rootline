"use strict";
// Shared helpers. A charger's data is untrusted, so it only reaches the page as text:
// el() and textContent, never innerHTML.

const $ = (id) => document.getElementById(id);

const RMS = {
  active: false,
  session: null,
  fieldMap: { fields: {}, alarm1_bits: [], alarm2_bits: [], message_types: {} },
  packets: 0,
  startedAt: null,
};

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

async function api(path, body, method) {
  const options = {};
  if (body !== undefined) {
    options.method = method || "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  } else if (method) {
    options.method = method;
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    // {error: "data_root_not_set", message, fix}: the code stays on the error for the caller
    const error = new Error(data.message || data.error || `Request failed (${response.status})`);
    error.code = data.message ? data.error : "";
    error.fix = data.fix || "";
    throw error;
  }
  return data;
}

function toast(title, message = "", type = "i") {
  const node = el("div", { class: `toast ${type}` },
    el("div", { class: "t-ttl", text: title }),
    message ? el("div", { class: "t-msg", text: message }) : null);
  $("toast-c").append(node);
  setTimeout(() => node.remove(), 4000);
}

function topicFor(msgType) {
  return `rms/ser/ac/${RMS.session.client_id}/${msgType}`;
}

async function publish(msgType, payload) {
  await api("/api/mqtt/publish", { topic: topicFor(msgType), payload });
}

function openOverlay(id) { $(id).hidden = false; }
function closeOverlay(id) { $(id).hidden = true; }

function clockFromSeconds(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(Math.floor(whole / 3600))}:${pad(Math.floor(whole / 60) % 60)}:${pad(whole % 60)}`;
}

function sortKeys(a, b) {
  return a.localeCompare(b, undefined, { numeric: true });
}
