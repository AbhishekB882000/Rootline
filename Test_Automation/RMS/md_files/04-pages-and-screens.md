# Pages and Screens

There is one page: `http://localhost:5000/`. It is a single-page application (SPA). All UI sections are panels, overlays, or modals within that single page.

---

## Main Layout (always visible)

```
┌─────────────────────────────────────────────────────────────────┐
│  TOPBAR (64px)                                                  │
│  [Brand logo] [Exicom RMS Logger] [MQTT Logger]                 │
│             [● IDLE / status strip]  [⚙ Settings] [■ Stop]     │
├────────────────────┬────────────────────────┬───────────────────┤
│  SETUP SIDEBAR     │  LOG PANEL             │  DECODER PANEL    │
│  (300px)           │  (flex-1)              │  (460px default,  │
│                    │                        │   resizable)      │
│  [Profile bar]     │  [Log toolbar]         │  [Dec toolbar]    │
│  [Setup form]      │  [Log output]          │  [Dec meta]       │
│  [Start button]    │                        │  [Dec topic]      │
│                    │                        │  [Dec body]       │
├────────────────────┴────────────────────────┴───────────────────┤
│  FOOTER (38px) — uptime, session info                           │
└─────────────────────────────────────────────────────────────────┘
```

---

## Topbar (`#topbar`)

**Left:**
- Brand mark: 36×36px gradient square with charger icon (SVG)
- Brand name: "Exicom RMS Logger" (17px, `--teal`, bold)
- Brand sub: "MQTT LOGGER" (9px, uppercase, muted)

**Center / Right:**
- Status strip: LED dot + status text (e.g. "IDLE", "LIVE — HH:MM:SS", uptime)
- Button: `⚙ Settings Config` → opens Settings Config overlay
- Button: `■ Stop` (red, `#btn-stop`) → calls `POST /api/stop`
- Button: `▶ Run Automation` (purple, `#btn-auto`) → opens Automation overlay
- Button: `⚙ Automation Config` → opens Automation Config modal
- Button: `📡 Remote Commands` (blue, `#btn-rc`) → opens Remote Commands overlay
- Button: `🔧 Admin Actions` (amber, `#btn-aa`) → opens Admin Actions overlay
- Button: `⚡ Firmware Brownout` (red-orange, `#btn-fbro`) → opens Firmware Brownout overlay

All action buttons except Stop are **disabled** when no session is active.

---

## Reconnect Banner (`#reconnect-banner`)

Shown below topbar when MQTTX reconnects.  
Blue background, text: `[message from watchdog]`

---

## Setup Sidebar (`#setup-panel`)

### Profile Bar (`#profile-bar`)

Label: "CONNECTION PROFILES" (uppercase, 10px)

Row 1:
- Dropdown (`#profile-select`): shows saved profile names + "— Select Profile —"

Row 2 (3 buttons):
- `Load` — loads selected profile into form
- `Save` — saves current form fields as profile (prompts for name)
- `Delete` — deletes selected profile

### Setup Header (`#setup-hdr`)

- `h2`: "Connection Setup"
- `p`: "Configure your RMS MQTT session"

### Form Fields (`#setup-form`)

Each field group (`.fg`) has a number badge (`.sn`), label (`.flabel`), and input.

| # | Label | Input ID | Type | Placeholder | Notes |
|---|-------|----------|------|-------------|-------|
| 1 | RMS Host URL | `#inp-url` | text | `e.g. charger-iot.spinrms.com` | Required |
| 2 | RMS Port | `#inp-port` | number | `8883` | Default 8883 |
| 3 | Charger MAC Address | `#inp-mac` | text | `e.g. B42F03987C79` | Colons/dashes stripped automatically |
| 4 | Charger Serial Number | `#inp-serial` | text | `e.g. DSPINAIRNAND001` | Required |
| 5 | Client ID (auto) | `#cid-box` | display only | — | Shows `SERIAL\|MAC` preview |
| — | _divider_ | — | — | — | — |
| 6 | CA Certificate | `#br-ca` | browse button + path display | `Click Browse →` | `.crt` / `.pem` / `.txt` |
| 7 | Client Certificate | `#br-cert` | browse button + path display | `Click Browse →` | `.crt` / `.txt` |
| 8 | Client Private Key | `#br-key` | browse button + path display | `Click Browse →` | `.key` / `.txt` |
| — | _divider_ | — | — | — | — |
| 9 | Log Output File | `#br-log` | save-as button + path display | `Click Save As →` | `.txt` |

**Start Button (`#btn-start`)**
- Label: "▶ Start RMS Logging Session"
- Full width, gradient, 44px
- Disabled until all required fields are filled
- When active: label changes to "■ Stop Session" and turns red

---

## Log Panel

### Log Toolbar (`#log-tb`)

Left to right:
- Label: "LIVE LOG" (uppercase, 10.5px, muted)
- Search input (`#search-inp`): pill-shaped, magnifier icon, placeholder "Filter log…"
- Message count badge (`#msg-count`): teal pill showing e.g. "247 msgs"
- Button: `⊞ Wrap` (`.tbtn`) — toggles word-wrap on log lines
- Button: `⋮⋮ Auto-scroll` (`.tbtn`, `.on` when enabled) — toggles auto-scroll to bottom
- Button: `⌫ Clear` (`.tbtn`) — clears log display
- Button: `💾 Save Log` (`.tbtn`) — exports log to text file

### Log Output (`#log-out`)

Empty state (`#log-empty`):
- Icon: connection/antenna SVG
- Text: "Waiting for MQTT packets…"
- Sub-text: "Start a session to begin receiving live log data"

Each log line (`.ll`):
- `.ll-ts`: timestamp (HH:MM:SS.mmm) in `--info` color
- `.ll-c`: line content
  - Error lines (`.ll.err`): content in `--error`
  - System messages (`.ll.sys`): italic, `--warn`
  - MQTT lines: message type badge + JSON payload (syntax highlighted)

**JSON syntax highlighting** classes:
- `.ht` (teal bold) — MQTT topic
- `.hk` (blue) — JSON key
- `.hs` (green) — JSON string value
- `.hn` (purple) — JSON number
- `.hb` (amber) — JSON bool/null
- `.he` (red bold) — Error keyword

**Message Type Badge (`.msg-badge`):**
- Background/text color from `MESSAGE_TYPES[msg_type].color`
- Text: e.g. "STATUS", "AUTH.REQ", "SYSINFO.CONF"

---

## Decoder Panel (`#dec-panel`)

Width: 460px (resizable via drag handle `#dec-resize`). Hidden when toggled.

### Decoder Toolbar (`#dec-tb`)

- Label: "PACKET DECODER" (uppercase, muted)
- Tab group (`.dec-tabs`): **Status** | **SysInfo** | **Settings** | **Auth** | **Alarms** | **Validate**
- Button: `× Close` — hides decoder panel

### Decoder Meta Bar (`#dec-meta`)

- Packet type pill (`#dec-ptype`): e.g. "STATUS"
- Timestamp (`#dec-pts`): e.g. "14:22:31.456"
- Warnings label (`#dec-warns`): shows warning count when > 0
- Validation badge (`#dec-valid`): PASS / WARN / FAIL

### Decoder Topic Bar (`#dec-topic`)

Full MQTT topic string, word-wrapped.

### Decoder Body (`#dec-body`)

Shows content for the active tab. Each decoded packet is grouped by section.

**Section Header (`.dec-sec-hdr`):**
- Teal left border, teal-ultra background
- Uppercase section name (e.g. "SYSTEM STATUS PARAMETERS")

**Decoder Table (`.dec-table`):**

| Column | CSS class | Content |
|--------|-----------|---------|
| Key | `.dec-key` | Dot-notation key (e.g. `51.1.1`), monospace, muted |
| Parameter | `.dec-name` | Human name (e.g. "L1 Phase Voltage") |
| Value | `.dec-val` | Formatted value; `.enum` class → teal color |
| Unit | `.dec-unit` | Engineering unit (V, A, kWh, etc.) |
| Status | `.dec-status` | `✓` (`.ok`), `⚠` (`.warn`), `✗` (`.oor`) |

Row colors:
- `.row-warn` — amber background
- `.row-oor` — red background
- `.row-unknown` — 65% opacity

**Confidence badges:**
- `.conf-inf` (amber) — "~" — inferred parameter
- `.conf-unk` (steel) — "?" — unknown parameter

**Alarms Tab:**
- Grid of alarm bits (`.alarm-grid`)
- Each bit: `.alarm-item` — shows name, `.active` turns red with glowing dot

**Validate Tab:**
Validation Report cards (`.vr-card`):
- Pipeline summary row with counts: Total Raw → Flattened → Decoded → Rendered → Mapped
- Table: Total raw fields, Decoded, Mapped, Unknown, Duplicates, Missing
- Unknown keys listed (`.vr-unknown-key`)
- Warning and error messages

---

## Config Editor (inside Decoder Panel — Settings tab)

Appears when a `cfg.conf` or Settings packet is decoded.

**Config Toolbar (`#cfg-toolbar`):**
- State label (e.g. "VIEWING", "EDITING")
- Pending changes badge (amber pill, count)
- Button: `Discard` (`.cfg-btn.secondary`) — clears all edits
- Button: `Send Changes` (`.cfg-btn.primary`) — publishes `set.req`

**Progress Bar (`#cfg-progress`):**
Steps: `cfg.req` → `cfg.conf` → `set.req` → `set.conf` — each step shows ✓ (done) / ⟳ (active) / ✗ (error)

**Edit Table:**
Same as decoder table, but with an extra column: editable input (`.ec-select` for enums, `.ec-text` for strings, `.ec-num` for numbers). Modified rows highlighted amber (`.row-modified`).

---

## SysInfo Refresh Bar (`#sysinfo-bar`)

Shown above decoder body when SysInfo tab is active.
Button: `↺ Request SysInfo` → publishes `sysinfo.req` topic.

---

## Status Refresh Bar (`#status-bar`)

Shown above decoder body when Status tab is active.
Button: `↺ Trigger Status` → publishes `trig.stat` topic.

---

## Footer (`#footer`)

Left to right:
- Session icon + "Session: **active** / **inactive**"
- Packet icon + "Packets: **N**"
- Device icon + Client ID (when connected)
- Uptime counter (`#fi-upt`) — right-aligned

---

## Toast Notifications (`#toast-c`)

Fixed top-right stack. Each toast (`.toast`):
- `.s` (green left border) — success
- `.e` (red left border) — error
- `.i` (blue left border) — info
- Title (`.t-ttl`) + message (`.t-msg`)
- Auto-dismiss after 4 seconds

---

## Validate Modal (`#val-modal`)

Triggered by clicking validation badge. Backdrop-blurred overlay.
Title: "Packet Validation Details"
Content: Per-packet validation report tables.

---

## Settings Config Overlay (`#sc-overlay`)

Full-screen blurred overlay. Width: up to 1500px.

**Header (`#sc-hdr`):**
- Title: "Parameter Settings Config"
- Search input (`#sc-search`): filter by key or name
- Checkbox: "Show only configured" (`#sc-only-cfg`)
- Counter badge: "N modified" (amber)
- Button: `Reset All` — clears all overrides
- Button: `Save Config` — saves to `settings_config.json`
- Button: `✕` (`#sc-close`)

**Summary Bar (`.sc-summary`):**
Stats: Total Parameters | Configured | Unconfigured | Modified

**Table Groups (`.sc-group`):**
Grouped by section (collapsible). Each group has a header and a table.

**Table Columns (`.sc-table`):**

| Column | Content |
|--------|---------|
| Key | Dot-notation key |
| Parameter Name | Field name from field map |
| Display Name | Override display name (editable) |
| Unit | Engineering unit (editable) |
| Min | Minimum value override (editable) |
| Max | Maximum value override (editable) |
| Data Type | `str` / `float` / `int` / `auto` (editable) |
| Read Only | Checkbox |
| Current Value | Value from last decoded packet |

---

## Automation Config Modal (`#auto-cfg-modal`)

480px centered modal.
Title: "Automation Configuration"

**Groups and fields:**

**Timeouts:**
| Label | Input ID | Unit |
|-------|----------|------|
| Online timeout | `acfg-online` | s |
| CTRL.CONF timeout | `acfg-ctrl` | s |
| AUTH timeout | `acfg-auth` | s |
| SYSINFO timeout | `acfg-sysinfo` | s |
| SETTINGS timeout | `acfg-settings` | s |
| STATUS timeout | `acfg-status` | s |

**Status Packet Check:**
| Label | Input ID | Unit |
|-------|----------|------|
| Packet count | `acfg-statcnt` | packets |
| Expected interval | `acfg-interval` | s |
| Tolerance | `acfg-tol` | % |

**Report:**
| Label | Input ID | Unit |
|-------|----------|------|
| Test run count | `acfg-runs` | runs |
| PDF default directory | `acfg-pdfdir` | path |

Buttons: `Cancel` | `Save`

---

## Automation Overlay (`#auto-overlay`)

860×620px centered modal.
Title: "Connection Verification Automation"

**Header:**
- Title + status pill (`#auto-status-pill`): e.g. "READY", "RUNNING", "PASS", "FAIL"
- Run counter pill (`#auto-run-counter`): "Run N / M"
- Close button

**Left sidebar (`#auto-steps-panel`):**
Steps list — each step (`.auto-step`) shows number circle + label + sub-label + elapsed time:

| # | Label | Sub-label |
|---|-------|-----------|
| 1 | Wait for Online | Waiting for AUTH |
| 2 | Send Reboot | ctrl.req → Remote Reboot |
| 3 | Wait CTRL.CONF | Confirming reboot |
| 4 | Wait AUTH | auth.req from device |
| 5 | Wait SYSINFO | sysinfo.conf |
| 6 | Wait SETTINGS | cfg.conf |
| 7 | Collect STATUS | N × status packets |

Step states: default (pending) / `.active` (teal) / `.done` (green) / `.failed` (red)

**Right panel (`#auto-log-panel`):**
- Header: "AUTOMATION LOG"
- Scrollable log (`#auto-log`): entries with timestamp, state column, message
  - `.pass` — green message
  - `.fail` — red message
  - `.warn` — amber message

**Footer (`#auto-ftr`):**
- Elapsed timer (`#auto-elapsed`): HH:MM:SS, large monospace
- Progress bar: 0→100% gradient fill
- Progress label: e.g. "Step 3 of 7"
- Button: `Cancel` — stops automation

**Offline Dialog (`#auto-offline-dialog`):**
- Title: "Charger Offline"
- Message: "The charger has not come online within the timeout. Do you want to wait longer?"
- Countdown timer (amber, 30px monospace)
- Buttons: `Abort` | `Wait`

**Completion Dialog (`#auto-complete-dialog`):**
- Icon: ✅ or ❌
- Title: "Automation Complete" / "Automation Failed"
- Verdict pill: PASS / FAIL
- Summary: multi-line breakdown of which checks passed/failed
- Buttons: `Close` | `Generate PDF Report`

---

## Remote Commands Overlay

920px wide overlay.
Title: "Remote Commands"
Sub: "Send control commands to the charger via MQTT"

**Command cards grid (4 columns):**
| Command | Description |
|---------|-------------|
| Remote Start | Start charging session on connector |
| Remote Stop | Stop active charging session |
| Unlock Connector | Release mechanical lock |
| Reset (Soft) | Soft reset charger |
| Reset (Hard) | Hard reset charger |
| Availability Change | Set connector available/unavailable |
| Trigger Status | Request status packet |
| Trigger SysInfo | Request system info packet |

**Parameter panel:** Appears when a command requiring a parameter is selected (e.g. connector ID, transaction ID).

**Footer:** Status + `Send Command` button (teal gradient)

---

## Admin Actions Overlay

Similar structure to Remote Commands but with purple accent.
Title: "Admin Actions"

**Action cards grid (2 columns):**
| Action | Description |
|--------|-------------|
| Request Settings | Request cfg.conf packet |
| Request SysInfo | Request sysinfo.conf packet |
| Change Config | Edit and push settings |
| Factory Reset | Restore factory defaults |

---

## Firmware Brownout Overlay (`#fbro-overlay`)

980×700px centered modal.
Title: "Firmware Brownout Automation"

**Left Config Panel (`#fbro-cfg-panel`, 330px):**

**Firmware Sequence:**
- List of firmware items (`#fbro-fw-list`), each with:
  - "FIRMWARE URL N" label + remove button
  - URL input (`.fbro-fw-inp`)
  - Expected Version input (`.fbro-fw-inp`)
- Button: `+ Add Firmware URL`

**Cycle Configuration:**
- Input: Cycle Count (`#fbro-cycle-count`, numeric)
- Label: "cycles"

**Progress Section:**
- Row: Cycle Progress (current / total)
- Row: URL Progress (current FW index / total)
- Row: Overall Result (PASS / FAIL / STOPPED / idle)
- Status text block (`#fbro-status-text`): colored by state

**Action Buttons:**
- `▶ Start Firmware Brownout` (red-orange gradient)
- `■ Stop` (appears when running)
- `📄 Generate Report` (teal, appears when complete)

**Right log panel:**
Same structure as Automation log panel. Scrollable event log with colored entries.
