Phase 02 foundation plus the Phase 03 Login interface. Authentication, API integration, Dashboard and any session handling are not implemented.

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
