# Design System

## Design Tokens (CSS Custom Properties)

Defined as `:root` variables in `dashboard.html`.

### Brand Colors

| Token | Hex | Usage |
|-------|-----|-------|
| `--teal` | `#00BFA6` | Primary brand color, active states, borders |
| `--teal-h` | `#00A892` | Teal hover (darker) |
| `--teal-light` | `#E6F9F5` | Light teal background for badges |
| `--teal-ultra` | `#F0FDF9` | Very light teal for hover surfaces |
| `--green` | `#4ADE80` | Gradient end color |
| `--gradient` | `linear-gradient(135deg, #00BFA6 0%, #4ADE80 100%)` | Primary button / brand mark |

### Canvas Colors

| Token | Hex | Usage |
|-------|-----|-------|
| `--bg` | `#FFFFFF` | Page and panel background |
| `--panel` | `#FFFFFF` | Card surface |
| `--panel2` | `#F9FAFB` | Secondary panel / toolbar background |
| `--bg-subtle` | `#F3F4F6` | Subdued surface |

### Text Colors

| Token | Hex | Usage |
|-------|-----|-------|
| `--text` | `#111111` | Primary text |
| `--body` | `#333333` | Body text |
| `--secondary` | `#666666` | Secondary / label text |
| `--muted` | `#999999` | Placeholder / caption text |
| `--steel` | `#6B7280` | Table header text |

### Border Colors

| Token | Hex | Usage |
|-------|-----|-------|
| `--border` | `#E5E7EB` | Default border |
| `--border-2` | `#D1D5DB` | Stronger border / hover border |

### Semantic Status Colors

| Token | Hex | Usage |
|-------|-----|-------|
| `--success` | `#059669` | Pass, connected, OK |
| `--success-bg` | `#ECFDF5` | Success surface |
| `--success-border` | `#A7F3D0` | Success border |
| `--warn` | `#D97706` | Warning, modified, reconnecting |
| `--warn-bg` | `#FFFBEB` | Warning surface |
| `--warn-border` | `#FDE68A` | Warning border |
| `--error` | `#DC2626` | Error, fault, FAIL |
| `--error-bg` | `#FEF2F2` | Error surface |
| `--error-border` | `#FECACA` | Error border |
| `--info` | `#2563EB` | Info, timestamp text, links |
| `--info-bg` | `#EFF6FF` | Info surface |
| `--info-border` | `#BFDBFE` | Info border |

### Accent Colors (used in specific features)

| Hex | Usage |
|-----|-------|
| `#7C3AED` | Automation (purple) |
| `#9F67FF` | Automation gradient end |
| `#F97316` | Config editing / orange accent |
| `linear-gradient(135deg, #2563EB 0%, #60A5FA 100%)` | Remote Commands button |
| `linear-gradient(135deg, #D97706 0%, #FBBF24 100%)` | Admin Actions button |
| `linear-gradient(135deg, #DC2626 0%, #F97316 100%)` | Firmware Brownout button |

## Typography

| Token | Font Family | Usage |
|-------|-------------|-------|
| `--ff-body` | `'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif` | All UI text |
| `--ff-mono` | `'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace` | Log output, keys, values, timestamps |

**Font weights used:** 400 (normal), 500 (medium), 600 (semibold), 700 (bold)

**Base font size:** 13px on `<body>`

**Loaded from:** Google Fonts — Inter (wght 400;500;600;700) + JetBrains Mono (wght 400;500)

## Layout Tokens

| Token | Value | Usage |
|-------|-------|-------|
| `--sidebar-w` | `300px` | Setup sidebar width |
| `--header-h` | `64px` | Top bar height |
| `--r-card` | `12px` | Card border radius |
| `--r-inp` | `6px` | Input / button border radius |
| `--r-pill` | `9999px` | Pill badge border radius |

## Shadows

| Token | Value |
|-------|-------|
| `--shadow-sm` | `0 1px 3px rgba(0,0,0,0.04), 0 1px 2px rgba(0,0,0,0.02)` |
| `--shadow-md` | `0 4px 6px rgba(0,0,0,0.04), 0 2px 4px rgba(0,0,0,0.02)` |
| `--shadow-lg` | `0 10px 15px rgba(0,0,0,0.06), 0 4px 6px rgba(0,0,0,0.02)` |

## Component Styles

### Buttons

| Class / ID | Style | State variants |
|------------|-------|---------------|
| `#btn-start` | Gradient fill, white text, 44px tall, full-width | `:disabled` — muted; `.active` — red gradient |
| `#btn-stop` | Red background (`--error-bg`), red text | `:disabled` opacity 0.4 |
| `.tbtn` | White bg, 1px border, 30px tall | `.on` — teal light bg |
| `.pb-btn` | White bg, 1px border, 30px, flex-1 | hover — teal border |
| `.cfg-btn.primary` | Gradient fill | `:disabled` — opacity 0.4 |
| `.cfg-btn.secondary` | White bg, border | hover — red border |
| `#btn-auto` | Purple gradient | |
| `#btn-rc` | Blue gradient | |
| `#btn-aa` | Amber gradient | |
| `#btn-fbro` | Red-orange gradient | |

### Inputs

| Class | Style |
|-------|-------|
| `.finp` | 36px tall, 1px `--border-2`, radius `--r-inp` |
| `.finp.mono` | JetBrains Mono 11px |
| `.finp.inv` | Red border (validation error) |
| `.finp.ok` | Green border, success-bg |

### LED Indicator

| State | CSS class | Color | Animation |
|-------|-----------|-------|-----------|
| Idle | _(none)_ | `--border-2` | none |
| Connected | `.conn` | `--success` | pulse 1.5s |
| Connecting | `.connecting` | `--warn` | pulse 0.8s |
| Error | `.err` | `--error` | none |

### Badges / Pills

| Class | Color | Usage |
|-------|-------|-------|
| `.msg-badge` | Dynamic (from MESSAGE_TYPES color) | MQTT message type |
| `.val-badge.pass` | Green | Lossless decode |
| `.val-badge.warn` | Amber | Partial decode |
| `.val-badge.fail` | Red | Decode errors |
| `.conf-inf` | Amber | "Inferred" confidence |
| `.conf-unk` | Steel | "Unknown" field |

## Light Mode Only

The app is light-mode only. No `prefers-color-scheme` or dark theme is implemented.

## Responsive Rules

- The decoder panel has a drag handle (`#dec-resize`) — minimum width enforced in JS
- One breakpoint in the Remote Commands overlay: `@media (max-width: 720px)` collapses 4-column card grid to 2 columns
- No mobile layout — designed for desktop use (1280px+ recommended)

## Animations

| `@keyframes` | Usage |
|-------------|-------|
| `pulse` | LED indicator blinking |
| `slideT` | Toast notification slide-in |
| `modalIn` | Modal scale-in |
| `spin` | Loading spinner inside buttons |
