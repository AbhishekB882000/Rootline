"use strict";
// The live log panel.

const MAX_LOG_LINES = 3000;
const Log = {
  entries: [],
  wrap: false,
  autoScroll: true,
  selected: null,
  filter: "",
};

// Nodes for JSON text with colours, without ever treating it as markup.
function highlightJson(text) {
  const nodes = [];
  const token = /("(?:[^"\\]|\\.)*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  let last = 0;
  let match;
  while ((match = token.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    let cls = "hn";
    if (match[1]) cls = match[2] ? "hk" : "hs";
    else if (match[3]) cls = "hb";
    nodes.push(el("span", { class: cls, text: match[0] }));
    last = match.index + match[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function logLineNode(entry) {
  const node = el("div", { class: `ll ${entry.kind}` }, el("span", { class: "ll-ts", text: entry.ts }));
  const content = el("span", { class: "ll-c" });
  if (entry.kind === "mqtt") {
    const info = entry.packet ? entry.packet.topic_info : null;
    if (info) {
      const badge = el("span", { class: "msg-badge", text: (info.msg_type || "UNKNOWN").toUpperCase() });
      badge.style.backgroundColor = info.color;
      badge.title = info.label;
      content.append(badge);
    }
    content.append(el("span", { class: "ht", text: entry.topic }), " ", ...highlightJson(entry.payload));
    node.addEventListener("click", () => selectLogEntry(entry, node));
  } else {
    content.textContent = entry.line;
  }
  node.append(content);
  if (entry === Log.selected) node.classList.add("sel");
  return node;
}

function matchesFilter(entry) {
  return !Log.filter || entry.line.toLowerCase().includes(Log.filter);
}

function selectLogEntry(entry, node) {
  document.querySelectorAll(".ll.sel").forEach((line) => line.classList.remove("sel"));
  node.classList.add("sel");
  Log.selected = entry;
  Decoder.showPacket(entry.packet, entry.ts);
}

function addLogLine(kind, line, ts, extra = {}) {
  const entry = { kind, line, ts, ...extra };
  Log.entries.push(entry);
  const lines = $("log-lines");
  if (Log.entries.length > MAX_LOG_LINES) {
    const dropped = Log.entries.shift();
    if (matchesFilter(dropped) && lines.firstChild) lines.firstChild.remove();
  }
  $("log-empty").hidden = true;
  if (matchesFilter(entry)) {
    lines.append(logLineNode(entry));
    if (Log.autoScroll) $("log-out").scrollTop = $("log-out").scrollHeight;
  }
}

function redrawLog() {
  $("log-lines").replaceChildren(...Log.entries.filter(matchesFilter).map(logLineNode));
  $("log-empty").hidden = Log.entries.length > 0;
}

function updateCounts() {
  $("msg-count").textContent = `${RMS.packets} msgs`;
  $("fi-packets").textContent = RMS.packets;
}

function exportLog() {
  const text = Log.entries.map((entry) => `${entry.ts}  ${entry.line}`).join("\r\n");
  const stamp = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15);
  const link = el("a", {
    href: URL.createObjectURL(new Blob([text], { type: "text/plain" })),
    download: `rms_log_${stamp}.txt`,
  });
  link.click();
  URL.revokeObjectURL(link.href);
}

function initLog() {
  $("search-inp").addEventListener("input", (event) => {
    Log.filter = event.target.value.trim().toLowerCase();
    redrawLog();
  });
  $("btn-wrap").addEventListener("click", () => {
    Log.wrap = !Log.wrap;
    $("btn-wrap").classList.toggle("on", Log.wrap);
    $("log-lines").classList.toggle("wrap", Log.wrap);
  });
  $("btn-scroll").addEventListener("click", () => {
    Log.autoScroll = !Log.autoScroll;
    $("btn-scroll").classList.toggle("on", Log.autoScroll);
  });
  $("btn-clear").addEventListener("click", () => {
    Log.entries = [];
    Log.selected = null;
    redrawLog();
  });
  $("btn-save-log").addEventListener("click", exportLog);
}
