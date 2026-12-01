# Components

All components are implemented as CSS classes + vanilla JS functions inside `templates/dashboard.html`. There is no component framework.

---

## Brand Mark

**Usage:** Topbar left.  
**HTML class:** `.brand-mark`  
**Visual:** 36×36px rounded square (border-radius 8px), gradient background, charger SVG icon (white stroke).  
**Text:** `.brand-name` "Exicom RMS Logger", `.brand-sub` "MQTT LOGGER"

---

## LED Status Indicator

**Usage:** Topbar status strip.  
**HTML class:** `.led`  
**Variants:**

| Class | Color | Animation |
|-------|-------|-----------|
| _(none)_ | `--border-2` (grey) | none |
| `.conn` | `--success` (green) | pulse 1.5s |
| `.connecting` | `--warn` (amber) | pulse 0.8s |
| `.err` | `--error` (red) | none |

Set via JavaScript: `led.className = 'led ' + state`

---

## Toast Notification

**Usage:** Fixed top-right stack.  
**HTML:** `.toast` inside `#toast-c`  
**Variants:** `.s` (success, green border), `.e` (error, red), `.i` (info, blue)  
**Behavior:** Auto-dismiss after 4 seconds. Stack grows downward.  
**Props:**
- `title`: bold text (`.t-ttl`)
- `message`: muted text (`.t-msg`)

**JS function:** `toast(title, msg, type)` where type is `'s'`, `'e'`, or `'i'`

---

## Message Type Badge

**Usage:** Inline in each log line that contains an MQTT packet.  
**HTML class:** `.msg-badge`  
**Props:**
- `text`: message type label (e.g. "STATUS", "AUTH.REQ")
- `backgroundColor`: from `MESSAGE_TYPES[type].color`
- `color`: white text

**Source:** `MESSAGE_TYPES` registry in `decoder/protocol.py` (served via `/api/field-map`)

---

## Form Field Group (`.fg`)

**Usage:** Setup sidebar form.  
**Structure:**
```html
<div class="fg">
  <div class="flabel">
    <span class="sn [ok]">N</span>
    Label text
  </div>
  <input class="finp [mono] [inv] [ok]" ...>
  <span class="fhelp">Helper text</span>
  <span class="ferr">Error text</span>
</div>
```

**Number badge (`.sn`):** Turns teal (`.ok`) when field is valid.

---

## Browse-File Row (`.br-row`)

**Usage:** CA cert, client cert, key, log file inputs.  
**Structure:**
```html
<div class="br-row">
  <div class="br-path [has]">path/to/file or placeholder</div>
  <button class="br-btn">Browse →</button>
</div>
```

`.has` class on `.br-path` → green border + text indicating file is selected.

**Props:**
- `title`: dialog title
- `filetypes`: array of [label, pattern] pairs

---

## Client ID Box (`.cid-box`)

**Usage:** Auto-generated client ID preview in setup form.  
**Appearance:** Teal-ultra background, monospace font, `SERIAL|MAC` format.  
**Empty state:** `.empty` class — muted color, subtle background.

---

## Decoder Table (`.dec-table`)

**Usage:** Decoder panel body — one per decoded message type.  
**Columns:** Key | Parameter | Value | Unit | Status  
**Props per row:**
- `key`: dot-notation key string
- `name`: human-readable parameter name
- `value`: raw value
- `displayed`: formatted display value
- `unit`: engineering unit
- `is_enum`: boolean — if true, value rendered in teal
- `status`: `'ok'` | `'warn'` | `'oor'`
- `confidence`: `'confirmed'` | `'inferred'` | `'unknown'` | `'excel'`

---

## Section Header (`.dec-sec-hdr`)

**Usage:** Groups parameter rows inside decoder table.  
**Visual:** Teal 3px left border, teal-ultra background, uppercase section name.  
**Props:**
- `text`: section name (from `SECTION_NAMES` / `FINE_SECTIONS`)

---

## Alarm Grid (`.alarm-grid`)

**Usage:** "Alarms" tab in decoder panel.  
**Structure:** 2-column CSS grid of `.alarm-item` elements.  
**Per item:**
- `.al-dot`: 7px circle, red (`.active`) or grey (`.ok`)
- Text: alarm name
- State: `.active` (red bg, bold) or `.ok` (muted)

**Source:** `ALARM1_BITS` and `ALARM2_BITS` arrays from `/api/field-map`

---

## Profile Selector

**Usage:** Top of setup sidebar.  
**Components:**
- `<select id="profile-select">` — populated from `GET /api/profiles`
- `Load` button — copies profile fields into form
- `Save` button — calls `POST /api/profiles` with current form values
- `Delete` button — calls `DELETE /api/profiles/:name`

---

## Config Edit Table

**Usage:** Settings tab in decoder panel when a `cfg.conf` packet is selected.  
**Extends** Decoder Table with an editable column:

| Data type | Control |
|-----------|---------|
| enum | `<select class="ec-select">` |
| str | `<input class="ec-text">` |
| number | `<input class="ec-num" type="number">` |
| read-only | `<span class="ec-readonly">value</span>` |

Modified rows get class `.row-modified` (amber background) and a dot indicator (`.mod-dot`).

---

## Config Progress Steps

**Usage:** Config toolbar progress bar.  
**HTML class:** `.cfg-progress-steps`  
**Steps:** `cfg.req → cfg.conf → set.req → set.conf`  
Each step (`.cfg-step`) has an icon (`.cps-icon`) and label.  
**States:** default (muted) / `.active` (amber) / `.done` (green) / `.error` (red)

---

## Automation Step Item (`.auto-step`)

**Usage:** Left sidebar of Automation overlay.  
**Structure:**
```html
<div class="auto-step [active|done|failed]">
  <div class="auto-step-num">N</div>
  <div>
    <div class="auto-step-label">Step Name</div>
    <div class="auto-step-sub">Sub description</div>
    <div class="auto-step-elapsed">+12.4s</div>
  </div>
</div>
```

---

## Automation Log Entry (`.auto-log-entry`)

**Usage:** Right log panel of Automation overlay.  
**Structure:**
```html
<div class="auto-log-entry [pass|fail|warn]">
  <span class="auto-log-ts">HH:MM:SS</span>
  <span class="auto-log-state">STEP_NAME</span>
  <span class="auto-log-msg">message text</span>
</div>
```

---

## Command Card (`.cmd-card`)

**Usage:** Remote Commands and Admin Actions overlays.  
**Structure:**
```html
<div class="cmd-card [selected] [cmd-card-disabled]">
  <div class="cmd-card-icon"><svg>…</svg></div>
  <div class="cmd-card-name">Command Label</div>
</div>
```

**States:** default / `.selected` (teal border + bg) / `.cmd-card-disabled` (greyed out)  
**Admin Actions variant:** purple instead of teal (`.cmd-cards.aa`)

---

## Firmware Item (`.fbro-fw-item`)

**Usage:** Firmware Brownout config panel.  
**Structure:**
```html
<div class="fbro-fw-item">
  <div class="fbro-fw-item-title">FIRMWARE URL N <button class="fbro-fw-remove">×</button></div>
  <div class="fbro-fw-row">
    <div class="fbro-fw-lbl">OTA URL</div>
    <input class="fbro-fw-inp">
  </div>
  <div class="fbro-fw-row">
    <div class="fbro-fw-lbl">Expected Version</div>
    <input class="fbro-fw-inp">
  </div>
</div>
```

---

## Validation Report Card (`.vr-card`)

**Usage:** "Validate" tab in decoder panel.  
**Structure:**
- `.vr-card-hdr`: section title with validation badge
- `.vr-table`: two-column label/value table
- Pipeline row: Raw → Flattened → Decoded → Rendered → Mapped counts with progress bars

---

## Settings Config Group (`.sc-group`)

**Usage:** Settings Config overlay.  
**Collapsible:** Clicking `.sc-group-hdr` toggles `.sc-toggle` rotation and hides rows.  
**Columns:** Key | Parameter Name | Display Name | Description | Unit | Min | Max | Data Type | Read Only | Current Value
