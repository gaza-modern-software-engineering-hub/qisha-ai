Foundation only (Phase 02). Login, Dashboard, authentication and API integration are not implemented; they await the Figma designs.

## Prerequisites

- **Node.js 24 LTS, 24.15.0 or newer** (`engines`: `>=24.15.0 <25`) and npm 10 or newer. `.nvmrc` pins 24.24.0, the version used for verification. The 24.15.0 floor comes from the locked dependencies (jsdom and w3c-xmlserializer require `^24.15.0` on the Node 24 line); it was derived from their `engines` fields, not run-tested. No Node runtime is vendored as a dependency.
- Install Node 24 with a version manager (for example nvm-windows, fnm or Volta) or the official installer, then run `nvm use` / `fnm use` in this folder (it reads `.nvmrc`). Other Node versions only produce an npm engines warning, so check `node -v` first.

## Run

`npm ci` then `npm run <script>`: `dev` · `build` · `typecheck` · `lint` · `test` · `format` · `format:check`

## Technical decisions

- **Node 24 LTS**: declared through `engines` and `.nvmrc` only. A project-local `node` npm package was tried and removed because its preinstall script exited non-zero and installed an unlocked platform package.
- Vite, React 19, TypeScript, npm, React Router, i18next + react-i18next, Lucide React, Vitest + React Testing Library, ESLint + Prettier.
- **Styling**: CSS Modules plus CSS custom properties in `src/styles/tokens.css` (provisional tokens pending Figma; status colors are an assumption).
- **Fonts**: Plus Jakarta Sans and Noto Sans Arabic via `@fontsource-variable/*` (SIL OFL 1.1), self-hosted.
- **Locale**: choice persists in `localStorage` (`qisha.locale`, locale code only). `en` (LTR) and `ar` (RTL). `useDocumentLocale` keeps `<html lang dir>` in sync; styles use logical properties.
- **Logo**: `src/assets/brand/qisha-logo.png` is a byte-identical copy of `assets/branding/qisha-logo.png` (355x138 PNG). Use `components/brand/Logo`.
- **Primitives**: `src/components/ui` (Button, Input, PasswordInput, Select, Card, Alert, LoadingState, EmptyState).
