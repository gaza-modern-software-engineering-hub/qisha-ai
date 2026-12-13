Phase 02 foundation, Phase 03 Login, and development-only previews of the Dashboard (04), Smart Data Import (05) and Training Programs & Participants (06). Authentication, API integration and session handling are not implemented; all previews use synthetic data under `/dev/*` and are absent from production builds.

## Prerequisites

- **Node.js 24 LTS, 24.15.0 or newer** (`engines`: `>=24.15.0 <25`) and npm 10 or newer. `.nvmrc` pins 24.24.0, the version used for verification. The 24.15.0 floor comes from the locked dependencies (jsdom and w3c-xmlserializer require `^24.15.0` on the Node 24 line); it was derived from their `engines` fields, not run-tested. No Node runtime is vendored as a dependency.
- Install Node 24 with a version manager (for example nvm-windows, fnm or Volta) or the official installer, then run `nvm use` / `fnm use` in this folder (it reads `.nvmrc`). Other Node versions only produce an npm engines warning, so check `node -v` first.

## Run

`npm ci` then `npm run <script>`: `dev` · `build` · `typecheck` · `lint` · `test` · `format` · `format:check`

## Technical decisions

- **Node 24 LTS**: declared through `engines` and `.nvmrc` only. A project-local `node` npm package was tried and removed because its preinstall script exited non-zero and installed an unlocked platform package.
- Vite, React 19, TypeScript, npm, React Router, i18next + react-i18next, Lucide React, Vitest + React Testing Library, ESLint + Prettier.
- **Styling**: CSS Modules plus CSS custom properties in `src/styles/tokens.css` (provisional tokens pending Figma; status colors are an assumption).
- **Fonts**: Plus Jakarta Sans (English, `@fontsource-variable/plus-jakarta-sans`) and IBM Plex Sans Arabic (Arabic UI, `@fontsource/ibm-plex-sans-arabic`, weights 400/500/600/700). Both are SIL OFL 1.1, self-hosted from the bundle; no Google Fonts requests. Tokens: `--font-latin`, `--font-arabic`, switched by `<html lang>`.
- **Locale**: choice persists in `localStorage` (`qisha.locale`, locale code only). `en` (LTR) and `ar` (RTL). `useDocumentLocale` keeps `<html lang dir>` in sync; styles use logical properties.
- **Logo**: `src/assets/brand/qisha-logo.png` is a byte-identical copy of `assets/branding/qisha-logo.png` (355x138 PNG). Use `components/brand/Logo`.
- **Primitives**: `src/components/ui` (Button, Input, PasswordInput, Select, Card, Alert, LoadingState, EmptyState).

## Login (Phase 03)

- Routes: `/login` (product), `/` (foundation shell), and `/dev/login-preview` (development only, stripped from production builds; simulates loading, failure and success).
- Code: `src/features/login`. The visual reference is the approved glassmorphism handoff; it is converted to React components, not embedded.
- **Authentication boundary**: `LoginPage` takes an injectable `authenticate(credentials): Promise<void>`. The product route uses `unavailableAuthenticator`, which always rejects, so every submission shows the generic failure state until a real service is connected. Credentials are read from uncontrolled inputs at submit time and are never stored, logged or turned into a token or session. No navigation happens on success.
- Remember-me and the help link are shown as in the design but inert (disabled) until requirements are confirmed. Only emptiness is validated; identifier format and password rules are undefined.
- Chart text alternatives: bar chart and trend line are `role="img"` with localized descriptions; skill rows carry visually hidden before/after text. All figures are labelled synthetic.

### Design deviations from the handoff (accessibility-driven)

- Placeholder `#55607E` (was `#7C87A6`).
- Error color uses the provisional `--color-danger` (`#A4262C`) instead of `#B3261E`.
- Glass is slightly darker (panel base 52%, cards 68%), the card sheen and top-left gradient highlights are softer, KPI tiles are darker, and small gold figures sit on a dark local pill. The panel kicker uses the derived gold tint `#FBE3B0` (`--color-accent-tint`). Reason: contrast of small text on composited glass.
- Compact desktop heights: the cohort card sits lower and the stage minimum height is 600-620px so axis labels are never covered; the page scrolls naturally below that.
- The handoff's simulated success screen is not built into the product (no dashboard or session yet).

## Dashboard & navigation (Phase 04)

**Route (development only):** `/dev/dashboard-preview`. It is registered inside the `import.meta.env.DEV` guard in `src/app/routes.tsx`, so it and its synthetic fixture are not in production builds (`dist` was checked for `dashboard-preview`, `DEV PREVIEW` and the fixture). There is **no production Dashboard route**: no authentication contract is approved, so a protected page must not be exposed. Login behavior is unchanged and is not connected to the Dashboard.

**Shell (`src/components/shell/`)**: `AppShell`, `Sidebar`, `NavigationGroup`, `NavigationItem`, `MobileDrawer`, `TopBar`, `LanguageToggle`, `PageContent`. The sidebar has expanded/collapsed modes (preference stored under `qisha.sidebar.collapsed`), accessible tooltips in the rail, an independently scrolling `<nav>`, and a modal drawer at ≤900px (focus moves in, Tab is trapped, Escape/scrim/close restore focus to the menu button).
Navigation is grouped Workspace / Intelligence & Analytics / Administration. Only Overview is current; every other entry is an inert `aria-disabled` button labelled "Soon" (spoken as "not available yet"). No destination screens, routes or permissions are invented.

**Dashboard (`src/features/dashboard/`)**: `Dashboard` takes typed props (`dataset`, `filters`, `status`) and has no preview controls. The synthetic dataset is in `fixtures/`; derivation is the pure `model.ts` (`buildDashboardModel`). The Dev panel (Ready/Loading/Empty, simulated loading after a filter change) lives only in `preview/`. The view models are frontend types, not an API contract.

**Corrections to the handoff's calculations**

- Skill gap is clamped at 0 (`max(0, reference − value)`). The handoff produced a negative gap ("−-1") for Program A, Digital tools (78 + 3 = 81 > 80).
- Known limitation kept: skill values do not vary by period (as in the handoff); only the program changes them.
- Everything else (128 participants → 112 paired → +24 median → 86% completion at 12 months/all programs) was re-derived and is covered by `model.test.ts`.

**Design deviations**

- Handoff SVG icons are kept exactly (not Lucide), as on Login.
- Unavailable nav entries carry a small "Soon" pill; sidebar labels are white and the pill/kicker/AI-badge/AI-button have a darker backing for ≥4.5:1 contrast on glass.
- Arabic brand name is written قِسْها.
- Foundation `EmptyState`/`LoadingState` are not reused: the dashboard needs the handoff's card-level skeleton and empty styling.
- Preview controls float in a fixed panel so sticky offsets (8px) match the product shell.

**Final QA (Phase 04)**

- Sidebar scroll fade reduced to 12px with 14px bottom padding, so the last item (Governance) is fully opaque when the nav is scrolled to its end; the active item highlight is lighter-backed so Arabic "Overview" reaches 4.5:1.
- Verified in Chrome (LTR and RTL): skill-gap fills start at the reading-start edge and the reference marker sits at 80% from that edge; rail tooltips appear and are linked to their item with `aria-describedby` on real Tab focus and close on Escape.
- Remaining measured contrast note: at 1366x650 an item partly under the nav scroll fade measures 4.3-4.5:1 until scrolled (a scroll affordance, not resting text).

**Remaining limitations (not verified):** real screen readers (VoiceOver/NVDA/JAWS), real touch devices, browsers other than Chromium (Firefox/Safari), true 200% browser zoom (approximated with small viewports), OS-level reduced-motion (forced via Chrome flag), and the preview toast text contrast while it is on screen (short-lived, dark background).

## Smart Data Import (Phase 05)

Six-step wizard in `src/features/data-import/` (Upload → Preview → Mapping → Validation → Review → Summary), built from the approved handoff. Typed reducer in `wizard.ts`; synthetic fixture in `fixtures/`; presentation in `steps/`, `parts/`, `ImportWizard.tsx`.

- **Preview route (development only):** `http://127.0.0.1:5173/dev/data-import-preview` (`npm run dev`). Registered inside the `import.meta.env.DEV` guard in `src/app/routes.tsx`; absent from production builds (verified by grepping `dist`). `src/app/devNavigation.ts` enables navigation between the dev previews (since Phase 06: Overview, Data Import, Training Programs, Participants); `AppShell` gained an optional `onNavigate` prop and defines no production routes.
- **Everything is simulated.** No file is read, parsed, uploaded, stored or sent (dropped files are ignored; the sample fixture is used), no network, no persistence, no auth. Formats, destination fields, validation rules, required fields, duplicate/partial-import and retry policies are illustrative and pending backend confirmation. The template download is a disabled placeholder.
- **State rules:** selecting or removing a file resets the wizard; any mapping change clears the confirmation, resets filters and requires re-passing Validation/Review (`maxStep` capped at 3). Counts come from one source: 200 rows × 8 columns, mapping 6/8, validation 182/12/6, simulated run 197/200 = 98.5%, simulated retry 200/200 = 100%. Failed rows 73–75 are a simulated interruption, not validation findings.
- **Preview-only controls** (Ready/Loading/Empty/Clean/Failure) live in the floating dev panel, outside the reusable wizard, which receives the condition as a prop.
- **Deviations from the handoff:** stat numbers are static (no count-up); handoff short i18n keys kept under `dataImport.*`; nav entries enabled only in dev previews.
- **Not verified:** real screen readers, real touch devices, Firefox/Safari, true 200% zoom, OS-level reduced motion (forced via Chrome flag).

## Phase 06 — Training Programs & Participants (development preview)

Four views ported from the design handoff: Programs overview, Program details, Participants overview and Participant profile (`src/features/training/`).

- Preview URLs (dev server only): `/dev/training-preview/programs`, `/programs/:programId`, `/participants`, `/participants/:participantId`. The dev sidebar links Overview, Data Import, Training Programs and Participants to each other.
- All data is a synthetic fixture (`fixtures/syntheticTraining.ts`: 6 programs, 24 participants, 28 enrollments). Routes, fixtures and the dev state panel are excluded from production builds.
- Everything is a proposal, not backend-confirmed. No create/edit/export/enrollment/persistence, no AI predictions, no Skill Passport; those actions are visible but unavailable (`aria-disabled`).
- Assessment values are shown side by side with a non-causal disclaimer. A missing post score is "not recorded", never 0.
- Limitations: not verified with screen readers, real touch devices, Firefox/Safari, 200% zoom or OS-level reduced motion.

## Final branding — Frost & Gold

Approved identity applied across Login, Dashboard, shell (sidebar, collapsed rail, mobile drawer), Smart Data Import, Training Programs and Participants.

- **Logo:** `src/components/brand/Logo.tsx` takes `variant` = `dark` (transparent, for navy: frost-blue symbol #C4D3FE, gold dot + tagline #F5C36A, white wordmark), `light` (transparent, original colours) or `symbol` (compact, collapsed rail). Assets in `src/assets/brand/`; the original `qisha-logo.png` is kept unchanged. No white plate, no glow.
- **Tokens (`src/styles/tokens.css`):** `--color-pre` (gold), `--color-post` (navy), `--color-pre-outline`, `--color-logo-frost`. Pre-assessment is gold and post-assessment navy in every chart, legend and marker.
- Decorative light-blue chips/bars became gold; semantic, focus, disabled and missing-data treatments are unchanged. Fonts unchanged (Plus Jakarta Sans, IBM Plex Sans Arabic).
