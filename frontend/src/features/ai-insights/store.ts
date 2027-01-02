import { useSyncExternalStore } from 'react';
import type { ReviewStatus, ThemeKey } from './types';

/**
 * Local, temporary simulation of human review. It lives in memory only: nothing is persisted, sent or acted on, and
 * a page reload clears it. A real implementation needs a backend contract (who reviewed, when, audit) that does not
 * exist yet.
 */
interface ReviewState {
  rv: Readonly<Record<string, ReviewStatus>>;
  tr: Readonly<Partial<Record<ThemeKey, ReviewStatus>>>;
  ck: Readonly<Record<string, boolean>>;
}

const EMPTY: ReviewState = { rv: {}, tr: {}, ck: {} };
let state: ReviewState = EMPTY;
const listeners = new Set<() => void>();

const emit = (next: ReviewState) => {
  state = next;
  listeners.forEach((l) => l());
};

export function setReview(id: string, v: ReviewStatus): void {
  const rv = { ...state.rv };
  rv[id] = v; // 'needs' is stored explicitly so undo also works for items that start as reviewed/deferred
  emit({ ...state, rv });
}

export function setThemeReview(th: ThemeKey, v: ReviewStatus): void {
  const tr = { ...state.tr };
  tr[th] = v;
  emit({ ...state, tr });
}

export function setChecked(key: string, on: boolean): void {
  const ck = { ...state.ck };
  if (on) ck[key] = true;
  else delete ck[key];
  emit({ ...state, ck });
}

export function resetReviews(): void {
  emit(EMPTY);
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useReviews() {
  const s = useSyncExternalStore(
    subscribe,
    () => state,
    () => state,
  );
  return {
    review: (id: string, initial: ReviewStatus): ReviewStatus => s.rv[id] ?? initial,
    theme: (th: ThemeKey): ReviewStatus => s.tr[th] ?? 'needs',
    checked: (k: string): boolean => !!s.ck[k],
    touched: Object.keys(s.rv).length + Object.keys(s.tr).length + Object.keys(s.ck).length,
    setReview,
    setThemeReview,
    setChecked,
    reset: resetReviews,
  };
}
