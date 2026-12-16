# Tobi Desktop Global Spacing System (4px Baseline · Gestalt Semantic Tokens)

> **Language:** English · [简体中文](SPACING.zh-CN.md)

Tobi Desktop (`apps/desktop`) adopts a two-tier spacing token architecture built on a **strict 4px baseline step**:

1. **Primitive Scale (`--space-*`)**: Locked to a physical grid of `4px` multiples.
2. **Gestalt Semantic Tokens**: Assigned according to **logical relationships** and **nested containment hierarchy** between elements, rather than arbitrary pixel rounding.

---

## 1. 4px Primitive Scale

Defined in [tokens.css](src/renderer/styles/tokens.css) and mapped in [tailwind.config.js](tailwind.config.js).

| CSS Variable | Tailwind Key | Physical Value | Notes |
|---|---|---:|---|
| `--space-0` | `space-0` | `0px` | Zero spacing / flush |
| `--space-1` | `space-1` | `4px` | `1×4`, smallest perceptible unit (legacy `gutter-2xs`) |
| `--space-2` | `space-2` | `8px` | `2×4`, tightly coupled unit (legacy `gutter-xs`) |
| `--space-3` | `space-3` | `12px` | `3×4`, sibling sub-block gap (legacy `gutter-sm`) |
| `--space-4` | `space-4` | `16px` | `4×4`, standard card / logical group (legacy `gutter-md`) |
| `--space-5` | `space-5` | `20px` | `5×4`, workbench / Inspector canvas (legacy `pane-pad`) |
| `--space-6` | `space-6` | `24px` | `6×4`, conversation stream canvas / major group (legacy `gutter-lg`) |
| `--space-8` | `space-8` | `32px` | `8×4`, page-level region (legacy `gutter-xl` / `section`) |
| `--space-10` | `space-10` | `40px` | `10×4`, empty-state vertical whitespace |
| `--space-12` | `space-12` | `48px` | `12×4`, frameless title bar / top chrome height (legacy `gutter-2xl`) |
| `--space-16` | `space-16` | `64px` | `16×4`, page hero whitespace |

---

## 2. Gestalt Principles & Semantic Token Mapping

### 2.1 Proximity (`rel-*`)
> **Rule**: The tighter the logical coupling between elements, the smaller the physical gap; `atomic pair < related siblings < sibling sub-blocks < independent logical groups < sections < page-level regions`.

| CSS Variable | Tailwind (`gap-*` / `mt-*` / `mb-*`) | Physical Value | Logical Relationship & Typical Usage |
|---|---|---:|---|
| `--space-rel-tight` | `rel-tight` | `4px` | **Atomic pairing**: Icon + text label, title + subtitle, Label + Hint, icon and text inside a badge, inside inline chips |
| `--space-rel-related` | `rel-related` | `8px` | **Adjacent related siblings**: Toolbar icon button groups, tag lists, card header title & status badge, icon & copy block inside list items |
| `--space-rel-sibling` | `rel-sibling` | `12px` | **Sibling sub-blocks**: Adjacent fields/form rows inside a card, modal header title group & close button, timeline message entries |
| `--space-rel-group` | `rel-group` | `16px` | **Independent logical groups**: Between `StreamView` message blocks, between left copy & right controls in Settings rows, between blocks inside a `Modal` body |
| `--space-rel-section` | `rel-section` | `24px` | **Core sections**: Between category cards on the Settings page, between `SwarmOverviewTab` sections, empty-state illustration & onboarding group |
| `--space-rel-region` | `rel-region` | `32px` | **Page-level regions**: Standalone view header to main content area, strong visual separation between major settings groups |

### 2.2 Common Region & Containment (`inset-*`)
> **Containment Invariant**:
> - **Wider outside, tighter inside**: `parent container padding >= child block gap > child container padding >= atomic gap`
> - Example: Settings page margin `32px` > card gap `24px` >= card padding `16px` > row gap `12px` >= nested sub-list padding `8px` > atomic pair `4px`.

| CSS Variable | Tailwind (`p-*` / `px-*` / `py-*`) | Physical Value | Container Tier & Typical Usage |
|---|---|---:|---|
| `--space-inset-micro` | `inset-micro` | `4px` | **Innermost micro-container**: Popover / context menu outer frame, `tobi-inline-chip` horizontal padding, status micro-badges, status bar vertical padding |
| `--space-inset-xs` | `inset-xs` | `8px` | **Compact container / row**: Dropdown menu items, file tree scroll canvas, Alert banner vertical padding, left rail navigation groups |
| `--space-inset-sm` | `inset-sm` | `12px` | **Nested sub-card / compact header**: Notification/queue sub-cards, Popover header, Modal header vertical padding, `Button sm` horizontal padding |
| `--space-inset-md` | `inset-md` | `16px` | **Standard container / card**: `Modal` body, standard cards, `Composer` horizontal padding, top bar `px-inset-md`, `Button md` horizontal padding |
| `--space-inset-lg` | `inset-lg` | `20px` | **Workbench container**: Inspector / side drawer inner canvas, `Composer` bottom visual breathing room |
| `--space-inset-xl` | `inset-xl` | `24px` | **Reading & stream canvas**: `StreamView` standard-mode padding, Settings main top bar |
| `--space-inset-2xl` | `inset-2xl` | `32px` | **Widescreen canvas boundary**: Settings content horizontal margins, widescreen conversation stream horizontal gutter |

### 2.3 Figure-Ground & Overlays (`chrome-bar` / `float-*`)

| CSS Variable | Tailwind Key | Value | Purpose |
|---|---|---:|---|
| `--space-chrome-bar` | `chrome-bar` | `48px` | Frameless window title bar / view header height (`h-12`) |
| `--space-float-gap` | `float-gap` | `8px` | Safe gap between trigger and floating menu/Tooltip (also satisfies `top-14` = `48px + 8px = 56px`) |
| `--space-float-edge` | `float-edge` | `16px` | Safe viewport edge margin for Modal backdrops and Notification overlays |
| `--space-float-top` | — (CSS) | `60px` | Top Toast / notification layer offset from viewport top (`48px + 12px = 4×15`) |

---

## 3. Core Product View Nesting Matrix

```text
Window Shell
├── Top Chrome Bar (h-12 = 48px, px-inset-md = 16px)
│   └── Controls cluster (gap-rel-tight = 4px) · WindowControls (pr-inset-xs = 8px)
├── LeftRail
│   ├── Nav groups (px-inset-xs = 8px, gap-rel-tight = 4px)
│   └── Section break (mt-rel-group = 16px)
├── ThreadView (center stage)
│   ├── StreamView canvas (p-inset-xl lg:px-inset-2xl = 24px/32px, gap-rel-group = 16px)
│   │   ├── Prompt / Assistant / WorkLog cards (px-inset-sm py-inset-xs = 12x8)
│   │   │   └── Inline code / status pills (px-inset-xs py-0 leading-5 / leading-4)
│   │   └── Inline Diff / Code rows (px-inset-sm py-0 leading-5 = 20px = 5×4px)
│   └── Composer shell (px-inset-md pt-inset-sm pb-inset-xs = 16/12/8, gap-rel-related = 8px)
├── SettingsView
│   ├── Scroll canvas (px-inset-2xl pb-inset-2xl = 32px, gap-rel-section = 24px)
│   │   └── Section Card (px-inset-md py-inset-xs = 16x8)
│   │       └── SettingRow (py-inset-sm = 12px, gap-rel-group = 16px)
│   │           └── Label + Hint (gap-rel-tight = 4px)
└── Modals & Overlays (p-float-edge = 16px)
    └── Modal Header (px-inset-md py-inset-sm = 16x12) · Modal Body (p-inset-md = 16px, gap-rel-group = 16px)
```

> **Similarity Principle**: All inline status badges (Pill/Tag) across the application consistently use `px-inset-xs py-0 leading-4` (`16px` height) or `leading-5` (`20px` height); multi-line code blocks and Diff rows consistently use `leading-5` (`20px` line height); and icons paired with first-line text consistently use `inline-flex h-5 items-center` for vertical optical centering—completely eliminating 1px/2px pixel patches such as `mt-0.5` and `py-[1px]`.

---

## 4. Automated Static Guard

Every run of either command below automatically validates 4px grid compliance and token integrity:

```bash
npm --prefix apps/desktop run verify:spacing
npm --prefix apps/desktop run verify
```

[check-spacing.mjs](scripts/check-spacing.mjs) automatically blocks:
- Missing tokens or tokens in `tokens.css` and `tailwind.config.js` that are not multiples of `4px`;
- Any `0.5` / `1.5` / `2.5` / `3.5` / `-px` spacing classes or non-4px-multiple `[Npx]` arbitrary values in `src/renderer/**/*.{ts,tsx}`;
- Literal pixel values for `padding` / `margin` / `gap` in `src/renderer/styles/*.css` that are not multiples of `4px`.
