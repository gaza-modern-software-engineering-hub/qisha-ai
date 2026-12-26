Phase 02 foundation, Phase 03 Login, a production Light / Dark / System appearance system (09), and development-only previews of the Dashboard (04), Smart Data Import (05), Training Programs & Participants (06), Assessments (07), Advanced Analytics (08), AI Insights (09), Skill Passport (10) and Reports (11). Login, sign-out and the session guard use the M01 session API; no product area reads server data yet. All previews use synthetic data under `/dev/*` and are absent from production builds.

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
- **Authentication boundary**: `LoginPage` takes an injectable `authenticate` function. The product route uses the M01 session adapter (see "Session, sign-in and route guard"). Credentials are read from uncontrolled inputs at submit time and are never stored or logged. `LoginPage` itself never navigates; `LoginRoute` opens the requested protected page, or `/app`, once the server session is active.
- Remember-me and the help link are shown as in the design but inert (disabled) until requirements are confirmed. The form checks only that the fields are filled; the server checks the format.
- Chart text alternatives: bar chart and trend line are `role="img"` with localized descriptions; skill rows carry visually hidden before/after text. All figures are labelled synthetic.

### Design deviations from the handoff (accessibility-driven)

- Placeholder `#55607E` (was `#7C87A6`).
- Error color uses the provisional `--color-danger` (`#A4262C`) instead of `#B3261E`.
- Glass is slightly darker (panel base 52%, cards 68%), the card sheen and top-left gradient highlights are softer, KPI tiles are darker, and small gold figures sit on a dark local pill. The panel kicker uses the derived gold tint `#FBE3B0` (`--color-accent-tint`). Reason: contrast of small text on composited glass.
- Compact desktop heights: the cohort card sits lower and the stage minimum height is 600-620px so axis labels are never covered; the page scrolls naturally below that.
- The handoff's simulated success screen is not built into the product; a successful sign-in opens `/app`.

## Dashboard & navigation (Phase 04)

**Route (development only):** `/dev/dashboard-preview`. It is registered inside the `import.meta.env.DEV` guard in `src/app/routes.tsx`, so it and its synthetic fixture are not in production builds (`dist` was checked for `dashboard-preview`, `DEV PREVIEW` and the fixture). There is **no production Dashboard route**: the Dashboard reads no server data, so sign-in does not lead to it.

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

- **Preview route (development only):** `http://127.0.0.1:5173/dev/data-import-preview` (`npm run dev`). Registered inside the `import.meta.env.DEV` guard in `src/app/routes.tsx`; absent from production builds (verified by grepping `dist`). `src/app/devNavigation.ts` enables navigation between the dev previews (since Phase 07: Overview, Data Import, Training Programs, Participants, Assessments); `AppShell` gained an optional `onNavigate` prop and defines no production routes.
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

## Phase 07 — Assessments (development preview)

Five bilingual (AR/EN, RTL/LTR) views in `src/features/assessments/`, built on the Frost & Gold shell and the shared Training components/tokens (pre-assessment = gold, post-assessment = navy; heatmap uses the approved gold scale).

- **Preview URLs (development only, `npm run dev`, DEV-guarded in `src/app/routes.tsx`, absent from production builds):**
  - Overview: `/dev/assessments-preview`
  - Assessment details: `/dev/assessments-preview/records/A-1002-01-post`
  - Participant history: `/dev/assessments-preview/history/P-1002`
  - Paired comparison: `/dev/assessments-preview/compare/P-1014/PRG-02`
  - Skill results & cohort × skill heatmap: `/dev/assessments-preview/skills`
- **Architecture:** `types.ts` (proposed shapes, `AssessmentsAdapter`), `adapter.ts` + `fixtures/syntheticAssessments.ts` (synthetic data consistent with Phase 06), `model.ts` (pure, null-safe logic), views, `Assessments.module.css` (tokens only, new classes), `preview/AssessmentsPreview.tsx`. Missing scores are `null` and rendered as "—", never 0; every difference is descriptive (post − pre) with a non-causal note.
- **Tooltips** open on hover, keyboard focus and touch tap (tap elsewhere or Esc closes) — `useTooltip` in the training UI was extended without changing its API.
- **Not product features:** the preview state panel, synthetic data and the `/dev/*` routes. Statuses (Completed / Awaiting / Scheduled), the 0–100 scale and the skill model are proposals pending backend confirmation. No Backend/API/ML/NLP/AI, no real data, no dark mode (tokens keep it feasible).
- **Responsive checks** were done with browser viewport emulation (1440, 1366, 1024, 768, 390, 360); real iOS Safari / Android Chrome devices were not tested.

### Phase 07 — QA results, deviations and limitations

- **Gates (Node 24.24.0):** `typecheck`, `lint`, `format:check` clean; `npm run test` 12 files / 174 tests passed (126 pre-existing assertions untouched, 48 Assessments tests incl. numerical-consistency and regression tests); `npm run build` passes; `dist/assets/*.js` contains no `assessments-preview`, `syntheticAssessments`, `DEV PREVIEW` or fixture ids.
- **Responsive audit (headless Chromium/Edge emulation, EN + AR, five views):** 320, 360, 375, 390, 412, 768, 1024, 1366, 1440 px — no document-level horizontal overflow, active section tab visible, mobile inputs 16px, touch targets ≥ 44px, tooltips inside the viewport, no console errors. Not tested on physical iPhone/Android, Safari/WebKit or a screen reader.
- **Root cause of the earlier mobile displacement (Skill Results):** visually-hidden text in empty heatmap cells was `position:absolute` with no positioned ancestor inside the scroll container, so it escaped the clip and widened the page. Fixed with `position: relative` on `.hmw` (no global `overflow-x: hidden`). Pagination, chart labels and the compare difference block were also fixed at 320 px.
- **Numbers:** 53 records = 39 completed + 11 awaiting post + 3 scheduled; 28 enrolments = 14 complete pairs + 11 awaiting post + 3 without pre. Averages are kept unrounded; one display rule (`fmt`: nearest whole point, halves away from zero) is used everywhere. "Change" is the mean of per-pair differences, so displayed 42 → 61 shows +18 (not 19; unrounded 42.29 → 60.57, +18.29). Missing scores are `null`, shown as "—", never 0. Cells/cohorts with a single pair are marked "n=1"; no production suppression threshold is assumed.
- **Design deviations / assumptions:** pre/post skill bars are stacked as two rows (same colours) for legibility; Arabic count nouns use proper plural forms; the journey chart keeps time left-to-right in RTL (deliberate, `direction: ltr`); tooltip clamping/touch support was added to the shared Training tooltip.
- **Known limitations:** per-skill synthetic values differ slightly from Phase 06 skill values (the authoritative per-skill source is not confirmed); the adapter is synchronous and synthetic; heatmap cells and cards remain tab stops (carry tooltip text); no real API, auth or ML.

## Phase 08 — Advanced Analytics (development preview)

Read-only analytics over the same synthetic dataset as Phases 06 and 07 (`src/features/analytics`). Five views — Overview, Program comparison, Cohort analysis, Skill gaps, Assessment trends — share one global filter bar (date range, program, cohort, skill, search) whose state lives in the URL (`?dp=&program=&cohort=&skill=&q=&from=&to=`); unknown values in a link are ignored.

- **Preview routes (development only):** `/dev/analytics-preview`, `/programs`, `/cohorts`, `/skills`, `/trends`. Registered inside the `import.meta.env.DEV` guard in `src/app/routes.tsx`; absent from production builds. The production sidebar entry "Analytics" stays unavailable. The preview panel offers ready / loading / empty / failure / insufficient / no-results states.
- **Data seam (proposal, not a backend contract):** `AnalyticsDataSource.getDataset()` returns the Phase 07 `AssessmentDataset`; all metrics are pure functions in `metrics.ts` (tested against the handoff package's expected metrics).
- **Reused:** Training/Assessments shared UI (`Hero`, `StateBox`, `Skeleton`, `tipAttr`/tooltip, `Num`, `ChangeChip`, `SectionTabs` centring via `useCenterActive`), Frost & Gold tokens, no chart library (HTML/CSS/SVG).
- **Descriptive only:** no causal claims, significance tests, forecasts, ML or NLP. Missing values are a hatch or "—", never 0.

### Phase 08 — deviations and limitations

- **Number display (hybrid policy):** summary KPI cards, program cards and high-level chart labels show whole numbers (`fmt`, as in Phase 07: nearest whole, halves away from zero). Detailed tables, table alternatives, tooltips and chart accessible names show one decimal (`fmt1`/`signed1` in `metrics.ts`). Every calculation keeps full precision; rounding happens only at display, and differences (for example the cohort "vs program" column) are computed from the unrounded values. Apparent discrepancies are expected and explained: the overall change is +18 in the KPI card and +18.3 in tables; PRG-05 is +21 in a card and +20.5 in a table (20.5 rounds half away from zero); cohort C is +17 vs program +15 in whole-number labels but its "vs program" is +1.2 (16.5 − 15.3), not +2. The `n/a` and sample-size (`n=`) labels are localized.
- **Skill level** in Skill gaps is the mean of all scored records for the chosen basis (pre or post), as in the package, so pre and post may rest on different n (shown). Phase 07's skill delta uses pairs only; the two screens answer different questions and label their n.
- **Small samples:** `MIN_PAIRS = 3` and the reference level 70 (slider 60–85) are illustrative design values from the package; they flag, never hide. They must be confirmed before production.
- **Trends** count scored records (25 pre + 14 post = 39); three scheduled pre-assessments have no date or score and are not counted.
- **Export** is shown locked: no export contract exists.
- **Not tested:** real devices, Safari/WebKit, or a screen reader. Checks were automated tests plus headless-Chrome audits at 320–1440 px in English and Arabic.

## Phase 09 — AI Insights & Global Appearance (development preview + production appearance)

**Status: committed and pushed in `8db4e69` (PR #14). Closure corrections are described under "Phase 09 closure" below.** Phase 10 (Skill Passport) is described below; Phase 11 (Reports) is described below; Phase 12 (Governance) is described below.

### Global appearance (Light / Dark / System) — ships in production

- `src/appearance/`: `appearance.ts` (store, persistence, `bootScript`), `useAppearance.ts`, `AppearanceMenu.tsx` (+ CSS). The control sits in the top bar and on the Login screen (`variant="onDark"`).
- Resolved theme is written to `<html data-theme="light|dark">`, the preference to `data-appearance`, plus `color-scheme` and `<meta name="theme-color">`.
- An inline boot script in `index.html` (kept identical to `bootScript` by a unit test) applies the stored preference before first paint, so there is no flash.
- Only the preference string is stored (`qisha-appearance`). Storage failures are swallowed and the preference lives in memory. `prefers-color-scheme` changes apply live only while the preference is System. Language switching and navigation never reset it.
- Dark is built from semantic tokens in `src/styles/tokens.css` (`:root[data-theme='dark']`). Light token values equal the previously hard-coded literals. No colour inversion and no blanket filters. Hard-coded light colours in module CSS were replaced by tokens / `color-mix` of tokens. Text on gold fills (heatmaps) uses a constant navy (`--color-on-accent-ink`) in both themes.
- Brand: pre = gold, post = navy (lighter navy `#6e8df0` in Dark for contrast), gold heatmap scale and logo untouched. `--color-pre-outline` is the approved gold outline `#946200` in Light (see "Phase 09 closure") and `transparent` in Dark, where the gold fill already stands out from the surface.

### AI Insights — development preview only

- Routes (DEV-guarded, not in `dist`): `/dev/ai-insights-preview`, `/predictions`, `/nlp`, `/recommendations`, `/explainability`, `/readiness`. Code: `src/features/ai-insights/`. Nav item `ai` is enabled only by `devNavigation.ts`.
- Six views (Overview, Predictive, NLP, Smart Recommendations, Explainable AI, Model & Data Readiness) and nine preview states (ready, loading, empty, error, model unavailable, insufficient data, awaiting validation, explanation unavailable, no results).
- Everything is labelled illustrative. No model exists: no predictions, probabilities, accuracy, confidence, versions, dates, deployment, SHAP or importance values; model fields are visible placeholders. No individual rankings, no real NLP, no external service, **no AI Assistant / chat / LLM** (excluded from the handoff).
- Data: counts come from the shared Phase 06–08 synthetic dataset (28 enrolments, 14 pairs, 50 % descriptive coverage — coverage is explicitly not model readiness). Invented feedback texts, factor directions and insight examples live only in `fixtures/syntheticInsights.ts` (dev-only). Existing fixtures are unchanged. Thresholds (≥ 3 pairs / texts) are illustrative.
- Human review (review / defer / dismiss, checklists) is an in-memory simulation (`store.ts`): nothing is persisted, sent or acted on.
- Institution-specific adaptation is shown only as a proposed future capability.
- Filters and selections live in the URL and unknown values are dropped. Every chart has a table alternative.
- UI copy of the `aiInsights` namespace is in the shared locale JSON, so strings (not data, fixtures or routes) are present in the production bundle, like earlier dev-only modules.

### Differences from the handoff ZIP

React/CSS-Modules/i18next re-implementation (the ZIP is a design reference only); `#946200` adopted only as a Light outline token after contrast verification (see below); postMessage theme sync not used; handoff theme tokens adopted as dark values; the handoff's nine preview states are kept.

### Verification and limits

Responsive checks were done with Chromium emulation (320–1440 px, AR/EN, Light/Dark, no horizontal overflow); **no real devices, iOS Safari or screen readers were used**. Contrast was computed numerically for key token pairs; full WCAG conformance is not claimed.

### Phase 09 closure

- **Gold outline:** `--color-pre-outline` is `#946200` in Light. Measured: 5.24:1 on the white surface, 3.22:1 on the gold fill, 4.17:1 on the gold tint, 3.52:1 on the support blue, all at least 3:1 for non-text graphics. Dark stays `transparent`. Brand gold `#f5c36a`, the logo and the post navy are unchanged. Pinned by `src/styles/tokens.contrast.test.ts`.
- **Shared UI:** the icon set moved to `src/components/icons/TIcon.tsx` and `useLang` to `src/i18n/useLang.ts` (the Training module re-exports both). AI Insights now reaches into other features' UI/CSS only through `src/features/ai-insights/shared.ts`, enforced by a test. Training's `StateBox`, `Skeleton` and `Hero` and the Analytics / Assessments CSS modules are still where they were: a full move to `components/ui` is not done.
- **Tokens:** `--color-focus` is an alias of `--color-focus-ring`; in Dark, `--color-ok`, `--color-ok-bg`, `--color-er-bg` and `--color-wn-bg` are aliases of the success / danger / warning tokens (identical values). The remaining overlaps (`ok`/`success`, `er`/`danger`, `wn`/`warning` in Light and `er`/`danger` text in Dark) have slightly different values, so merging them would change colours and is left for a design decision.
- **Tests:** the boot-script test now runs the inline `index.html` script and the module script through 8 stored values x 4 media situations and compares the results (the old whitespace comparison did not detect a changed operator grouping). AI Insights has per-view, per-language state coverage, threshold boundary tests and an import-boundary test.
- **Wording and thresholds:** the baseline NLP / prediction status reads "Awaiting data (simulated)" (Arabic: "بانتظار البيانات (محاكاة)"). Threshold sentences take the number from `MIN_PAIRS` / `MIN_TEXTS` through `{{min}}` in both languages.
- **Logo:** `LOGO_SIZES.foundation` (148 px, the previous default) now sizes the foundation page logo; all other sizes are unchanged.
- **Small targets:** stand-alone links in tables and card titles, and the explainability checklist rows, now have at least 24 px hit areas (44 px for checklist rows on touch). Remaining items under 24 px in the browser probe are the search `<input>` inside its 40 px field (the whole field is the target), checkboxes inside 24 px label rows, and text links inside a sentence (WCAG 2.5.8 inline exception).
- **System mode:** verified in Chromium emulation (stored `system` or nothing stored follows `prefers-color-scheme`, live changes apply, an explicit Light or Dark ignores the OS, and the theme is set before DOMContentLoaded). Not tested on real devices or Safari.

### Outstanding dependencies (not part of the frontend)

Prediction target, model/NLP specification and validation, explanation method, institution data schema, review/audit persistence contract, governance approval.

## Phase 10 — Skill Passport (development preview)

The section tabs wrap or scroll with edge fades instead of clipping at narrow widths; Reports (Phase 11) reuses the same tab pattern.

- Routes (DEV-guarded): `/dev/skill-passport-preview`, `/:participantRef`, `/:participantRef/profile`, `/:participantRef/evidence`, `/:participantRef/preview`. Code: `src/features/skill-passport/`.
- Views: Overview, Individual Passport, Skill Profile & Progress, Evidence & History, Document Preview. Preview states: ready, loading, empty, error, no results, plus missing-data (P-1022), insufficient-evidence (P-1001) and partial-history (P-1009) participants.
- Evidence rules (`model.ts`) apply to **this development preview only and are not a production assessment policy**: only recorded assessments (done with a score) fill or compete for a pre/post slot; scheduled, awaiting and unscored records stay in the history without blocking it; several recorded candidates stay unresolved (no latest or highest attempt is picked); a missing score is never zero and a real zero is evidence; pre and post pair only within the same participant, program and cohort; duplicated or unmatched records are reported on screen.
- Program filters are keyed by program **and** cohort, so two cohorts of one program never merge. Test-only regression data: `fixtures/twoCohorts.ts`.
- No ranking, levels, readiness, predictions, certificates, verification codes, sharing or export. PDF export is a disabled placeholder.
- Data is the shared synthetic dataset; `fixtures/expectedMetrics.json` is used by tests only. UI strings of the `skillPassport` namespace are in the shared locale JSON, so strings (not data or routes) ship in the production bundle, like earlier dev-only modules.
- Verified with automated tests and Chromium emulation. No real devices, Safari or screen readers; no WCAG conformance claim.

## Phase 11 — Reports (development preview)

**Status: committed and pushed in `5bba06f` (PR #14, Draft).**

- Routes (DEV-guarded, absent from production builds): `/dev/reports-preview` (Overview), `/configure`, `/training`, `/skills`, `/institution`, `/document`. Code: `src/features/reports/`. The nav item `reports` is enabled only by `devNavigation.ts`; in the production sidebar it stays "Soon".
- Screens: Overview (summary, seven provisional categories, illustrative sample entries with search/type/status/period filters in the URL, cards or table), Configure (type, program, cohort, period, language, title, participant detail, sections, validation that blocks the preview with a stated reason, coverage and missing-data warnings), Training and assessment, Skills and participants, Institutional (all three render the selected sections), and a paper-style A4 Document preview (Fit Width and manual zoom 30–150%, page navigation, section jump, always-light paper).
- States: ready, loading, empty, error, no results, insufficient evidence, partial data, restricted (illustrative) and an invalid report reference.
- Metrics reuse `analytics/metrics` (`scope`, `aggregate`), so figures cannot diverge from Analytics; tests reconcile them with the Skill Passport evidence model. Missing is never shown as zero (a recorded zero is valid), cohorts are never merged, and complete pairs below 3 are not reported (the 3-pair threshold and the 0–100 reference level of 70 are **illustrative**, not institutional policy).
- Reconciliation (tests in `reconciliation.test.ts`): Reports pairs are **enrolment-level** and Skill Passport evidence is **skill-slot-level**; they are classified consistently per program, cohort, skill and date boundary (including recorded zeros, scheduled/unscored records and the same participant in two cohorts) but are different measures with different totals by design (14 enrolment pairs vs 38 complete slots). Duplicate eligible records are not resolved by Reports and need an approved retake policy.
- Privacy: participant-level pseudonymous reporting is an **unresolved production policy decision**; server-side suppression is not implemented. Period presets use a fixed illustrative fixture date (2026-12-11).
- Defaults: aggregate reporting; pseudonymous references (`P-####`) only on request; named participants are unavailable. AI Insights Summary stays unavailable until approved ML/NLP contracts exist. Report language is independent of the interface language.
- Not implemented by design: real PDF export or printing, backend generation, persistence, authorization, sharing, certificates, verification codes, QR. Nothing is generated or downloaded.
- Data is the shared synthetic dataset; the sample entries in `fixtures/samples.ts` are labelled illustrative. Strings of the `reports` namespace live in the shared locale JSON (strings, not data or routes, ship in the production bundle).
- Verified with automated tests and Chromium emulation only. No real devices, Safari or screen readers; no WCAG conformance claim. Backend contracts, export requirements, authorization and known limitations are documented in the Phase 11 review package (`PHASE11_*.md`), as `docs/` is local-only by repository policy.

## Phase 12 — Governance (development preview)

**Status: committed and pushed in `a1f7451` (PR #14, Draft). Development preview only.**

- Routes (DEV-guarded, absent from production builds): `/dev/governance-preview` (Overview), `/data`, `/privacy`, `/access`, `/model` (AI and models), `/audit`, `/policy`. Code: `src/features/governance/`. The nav item `governance` is enabled only by `devNavigation.ts`; in the production sidebar it stays "Soon".
- Everything is a **design proposal on synthetic data**: nothing is certified, enforced, approved or compliant, and there is no compliance score. "Reviewed" is not "Approved". Permissions are labelled "Proposed", not a security boundary; pseudonymous is not anonymous; no model accuracy, version, date, fairness or readiness is shown; every audit record is labelled synthetic.
- States: ready, loading, empty, error, no results, insufficient, partial, restricted, unavailable, pending. Restricted hides everything derived from the restricted dataset (counts, completeness, sort keys, actors, permission levels). Missing is never shown as zero.
- Simulated approve / defer / reject are local, reversible and in memory only; they never change a real status and are lost on reload.
- Logic is pure and typed in `model.ts` (reconciliation with the dataset, filter and URL sanitising, duplicate-id handling, invalid-reference recovery); presentation lives in `views/`, `ui.tsx`, `drawers.tsx` and `overlays.tsx` (modal layers with focus trap, Escape layering and focus return). The only cross-feature seam is `shared.ts`.
- Owner decisions OD-01..OD-08 remain **unresolved** and are listed, not decided. Backend dependencies BD-01..BD-08 are shown as unavailable.
- Not implemented by design: authentication, RBAC, audit logging, retention or deletion, model training or inference, export, backend requests, persistence.
- Strings of the `governance` namespace live in the shared locale JSON (strings, not data or routes, ship in the production bundle).
- Verified with automated tests and Chromium emulation only. No real devices, Safari or screen readers; no WCAG conformance claim. Backend integration requirements and known limitations are in the Phase 12 review package (`PHASE12_*.md`), as `docs/` is local-only by repository rule.

## Session, sign-in and route guard

Code: `src/features/login` (`sessionTransport.ts`, forms, `LoginRoute.tsx`) and `src/app/RequireSession.tsx`. Automated tests use stubbed responses. The session adapter has also been run by hand against a local synthetic backend over HTTPS; the pages have not been run in a browser against a server.

- **Sign-in** uses the same-origin CSRF and cookie-session endpoints and succeeds only after `GET /api/v1/session` reports `active`. If a session was opened but cannot be confirmed, the page signs it out; if that fails too, or the server never answered, it warns that the user may be signed in. The warning stays until a check of the current session settles it, and that check can lead to sign-out. A confirming reply that belongs to another session is also unconfirmed, and that session is left alone. A sign-in that succeeds after the visitor has left the page is signed out.
- **Verification:** when the server answers `mfa_pending`, the page asks for an authenticator-app code and sends it as `factor_type: "totp"`. The pending session's CSRF token is kept in memory only, so a reload means signing in again. Security keys (WebAuthn) are not supported here: the server supplies no challenge. The server does not say which method it expects, so a refused code and an unsupported method look the same.
- **Failures** are reported by cause: refused details (400 or 401), rate limit (429), service or network failure, unconfirmed sign-in, and any other reply. Each request is limited to 15 seconds. A `Retry-After` in seconds is shown and blocks another attempt until it has passed; the date form is ignored.
- **Guard:** `RequireSession` asks the server on every visit and shows nothing protected until the session is active. Without a session it opens `/login` and returns to the requested page afterwards, on this origin only. If the check fails it stays closed and offers a retry. Authorization of each request stays on the server.
- **Routes:** `/app` is the only protected route: a landing page with sign-out that says no product areas are connected. `/` and `/login` are public. The `/dev/*` previews are unguarded because they hold synthetic data and exist only in development builds.
- Session tokens, credentials and roles are never written to browser storage.
