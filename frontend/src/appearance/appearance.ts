/**
 * Global appearance (Light / Dark / System).
 *
 * Only the user's preference (`light` | `dark` | `system`) is stored, under one key, never any institutional or
 * personal data. Storage can be unavailable (private mode, blocked, quota): every access is guarded and the
 * preference then lives in memory for the session. The resolved theme is written to `<html data-theme>` and the
 * preference to `<html data-appearance>`; the same logic runs before first paint from `index.html` (see
 * `bootScript`) so a stored dark preference never flashes light.
 */
export type AppearancePreference = 'light' | 'dark' | 'system';
export type ResolvedTheme = 'light' | 'dark';

export const APPEARANCE_STORAGE_KEY = 'qisha-appearance';
export const APPEARANCE_OPTIONS: readonly AppearancePreference[] = ['light', 'dark', 'system'];
const DARK_QUERY = '(prefers-color-scheme: dark)';

export const isPreference = (v: unknown): v is AppearancePreference =>
  v === 'light' || v === 'dark' || v === 'system';

export function readStoredPreference(): AppearancePreference {
  try {
    const v = window.localStorage.getItem(APPEARANCE_STORAGE_KEY);
    return isPreference(v) ? v : 'system';
  } catch {
    return 'system';
  }
}

/** Returns false when the value could not be persisted (the in-memory preference still applies). */
export function storePreference(pref: AppearancePreference): boolean {
  try {
    window.localStorage.setItem(APPEARANCE_STORAGE_KEY, pref);
    return true;
  } catch {
    return false;
  }
}

export function systemPrefersDark(): boolean {
  try {
    return typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches;
  } catch {
    return false;
  }
}

export const resolveTheme = (pref: AppearancePreference, systemDark: boolean): ResolvedTheme =>
  pref === 'system' ? (systemDark ? 'dark' : 'light') : pref;

export function applyToDocument(pref: AppearancePreference, resolved: ResolvedTheme): void {
  const root = document.documentElement;
  root.dataset.theme = resolved;
  root.dataset.appearance = pref;
  root.style.colorScheme = resolved;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', resolved === 'dark' ? '#0b1329' : '#f2f3f8');
}

/**
 * Small external store consumed with useSyncExternalStore. Module state is initialised lazily so tests can
 * call `resetAppearanceForTests` after stubbing storage / matchMedia.
 */
interface Snapshot {
  preference: AppearancePreference;
  resolved: ResolvedTheme;
}

let snapshot: Snapshot | null = null;
let mql: MediaQueryList | null = null;
const listeners = new Set<() => void>();

function compute(pref: AppearancePreference): Snapshot {
  return { preference: pref, resolved: resolveTheme(pref, systemPrefersDark()) };
}

function commit(next: Snapshot): void {
  if (snapshot && snapshot.preference === next.preference && snapshot.resolved === next.resolved) return;
  snapshot = next;
  applyToDocument(next.preference, next.resolved);
  listeners.forEach((l) => l());
}

function onSystemChange(): void {
  if (snapshot && snapshot.preference === 'system') commit(compute('system'));
}

function onStorage(e: StorageEvent): void {
  if (e.key === null || e.key === APPEARANCE_STORAGE_KEY) commit(compute(readStoredPreference()));
}

function ensureStarted(): Snapshot {
  if (snapshot) return snapshot;
  snapshot = compute(readStoredPreference());
  applyToDocument(snapshot.preference, snapshot.resolved);
  try {
    if (typeof window.matchMedia === 'function') {
      mql = window.matchMedia(DARK_QUERY);
      mql.addEventListener('change', onSystemChange);
    }
  } catch {
    mql = null;
  }
  window.addEventListener('storage', onStorage);
  return snapshot;
}

/** Starts tracking (OS and cross-tab changes) as soon as the app boots, not only once a menu mounts. */
export function initAppearance(): void {
  ensureStarted();
}

export function getAppearanceSnapshot(): Snapshot {
  return ensureStarted();
}

export function subscribeAppearance(listener: () => void): () => void {
  ensureStarted();
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setAppearancePreference(pref: AppearancePreference): void {
  ensureStarted();
  storePreference(pref);
  commit(compute(pref));
}

export function resetAppearanceForTests(): void {
  mql?.removeEventListener('change', onSystemChange);
  window.removeEventListener('storage', onStorage);
  mql = null;
  snapshot = null;
  listeners.clear();
}

/**
 * Pre-paint bootstrap, inlined in index.html (kept in sync by a unit test). It only reads the preference and
 * sets two attributes plus `color-scheme`; it never throws.
 */
export const bootScript = `(function(){try{var p=null;try{p=localStorage.getItem('${APPEARANCE_STORAGE_KEY}')}catch(e){}if(p!=='light'&&p!=='dark')p='system';var d=p==='dark'||(p==='system'&&window.matchMedia&&window.matchMedia('${DARK_QUERY}').matches);var r=document.documentElement;r.setAttribute('data-theme',d?'dark':'light');r.setAttribute('data-appearance',p);r.style.colorScheme=d?'dark':'light'}catch(e){}})();`;
