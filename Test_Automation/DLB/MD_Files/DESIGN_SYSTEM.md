# Exicom Design System — Quick Reference

> Full specification: `Exicom_Dashboard_UI_Design_System.md` in the project root.

All UI in this project (web dashboard, desktop GUI, dialogs) follows the Exicom Design System v2.0.

---

## Core Tokens

### Brand Colors

| Token | Hex | Use |
|---|---|---|
| Teal | `#00BFA6` | Primary accent — active states, CTAs, borders, links |
| Teal Hover | `#00A892` | Hover/pressed teal elements |
| Teal Light | `#E6F9F5` | Selected rows, active badge backgrounds |
| Teal Ultra-Light | `#F0FDF9` | Hover wash, subtle section backgrounds |
| Green Accent | `#4ADE80` | Gradient partner, positive trends, success |

### Neutral Palette

| Token | Hex | Use |
|---|---|---|
| Black | `#111111` | Page titles, primary headings |
| Body | `#333333` | Body text, descriptions |
| Secondary | `#666666` | Labels, timestamps, meta |
| Muted | `#999999` | Placeholders, disabled text |
| Border | `#E5E7EB` | Card borders, dividers |
| BG Alt | `#F9FAFB` | Sidebar, alternating rows |
| BG Subtle | `#F3F4F6` | Input backgrounds, code blocks |
| BG Page | `#FFFFFF` | Page canvas, card backgrounds |

### Status Colors

| Status | BG | Text |
|---|---|---|
| Healthy | `#ECFDF5` | `#059669` |
| Warning | `#FFFBEB` | `#D97706` |
| Critical | `#FEF2F2` | `#DC2626` |
| Info | `#EFF6FF` | `#2563EB` |
| Neutral | `#F9FAFB` | `#6B7280` |

---

## Typography

- **Font:** Inter (Google Fonts) — `400`, `500`, `600`, `700` weights only
- **Monospace:** JetBrains Mono / Fira Code (hex display)
- **Max 3 font weights per page**

| Name | Size | Weight |
|---|---|---|
| Page Title | 1.75rem | 700 |
| Section Title | 1.25rem | 600 |
| Widget Title | 1.0625rem | 600 |
| Body | 0.9375rem | 400 |
| Small | 0.8125rem | 400 |
| XSmall | 0.75rem | 500 |
| Overline | 0.6875rem | 600 CAPS |

---

## Layout

| Dimension | Value |
|---|---|
| Sidebar (expanded) | 260px |
| Header height | 64px |
| Content max width | 1400px |
| Content padding | 24px |
| Card grid gap | 24px |

---

## Components Summary

| Component | Key Traits |
|---|---|
| KPI Card | White bg, 3px teal left border, 12px radius, shadow-sm |
| Generic Card | White bg, 1px border, 12px radius |
| Button Primary | Teal bg, white text, 6px radius |
| Button Secondary | Transparent, gray border |
| Badge / Pill | Rounded-full, status color bg + text |
| Progress Ring | SVG circle gauge, color by threshold |
| Progress Bar | 6–8px height, teal fill, rounded-full |
| Modal | 16px radius, scale + fade animation |
| Slide Panel | 480px, slides from right |
| Toast | Top-right, teal/status left border |

---

## Rules

- Teal is an **accent** — never flood large surfaces
- Shadows are **subtle** — `shadow-sm` at rest, `shadow-md` on hover
- **No gradients** inside chart elements
- **Lucide React** icons exclusively (no emoji, no mixed libraries)
- **Bottom-only** table row borders (no vertical cell borders)
- Status communicated with **badge + icon** together, never color alone
- `prefers-reduced-motion` must disable all animations

---

## CSS Variables (from `style.css`)

```css
--color-teal:           #00BFA6;
--color-teal-hover:     #00A892;
--color-teal-light:     #E6F9F5;
--color-black:          #111111;
--color-body:           #333333;
--color-border:         #E5E7EB;
--color-bg-alt:         #F9FAFB;
--color-bg-page:        #FFFFFF;
--shadow-card:          0 1px 3px rgba(0,0,0,0.04), 0 1px 2px rgba(0,0,0,0.02);
--shadow-card-hover:    0 4px 6px rgba(0,0,0,0.04), 0 2px 4px rgba(0,0,0,0.02);
--sidebar-width:        260px;
--header-height:        64px;
--radius-xl:            12px;
```
