import { createContext, useCallback, useContext, useMemo, useReducer, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { RETD } from './fixtures/data';
import {
  FILTER_KEYS,
  completeness,
  referenceStats,
  sanitizeFilters,
  type Decisions,
  type Filters,
  type FilterKey,
  type RefStats,
  type SortState,
} from './model';
import type { AssessmentDataset } from './shared';
import type { Bi, DecisionKind, Drawer, GovSim, GovView, Lang } from './types';

export type TFn = (key: string, values?: Record<string, string | number>) => string;

/** Everything the preview remembers. It lives in memory only: leaving the page or reloading discards all of it. */
export interface GState {
  dec: Decisions;
  ret: Record<string, number>;
  sreq: { id: string; t: string; p: string }[];
  role: string;
  asRole: string;
  areview: boolean;
  mlane: string;
  open: Record<string, boolean>;
  sort: Record<string, SortState>;
  page: Record<string, number>;
}

export const initialState = (): GState => ({
  dec: {},
  ret: { ...RETD },
  sreq: [],
  role: 'adm',
  asRole: 'adm',
  areview: false,
  mlane: 'all',
  open: {},
  sort: {},
  page: {},
});

type Action =
  | { type: 'decide'; id: string; d: DecisionKind; note: string }
  | { type: 'undo'; id: string }
  | { type: 'clearDec' }
  | { type: 'ret'; id: string; v: number }
  | { type: 'retReset' }
  | { type: 'req'; t: string; p: string }
  | { type: 'role'; id: string }
  | { type: 'asRole'; id: string }
  | { type: 'areview' }
  | { type: 'lane'; id: string }
  | { type: 'open'; id: string; v: boolean }
  | { type: 'sort'; table: string; k: string }
  | { type: 'page'; table: string; n: number }
  | { type: 'resetPage'; table: string };

function reducer(s: GState, a: Action): GState {
  switch (a.type) {
    case 'decide':
      return { ...s, dec: { ...s.dec, [a.id]: { d: a.d, note: a.note.slice(0, 200) } } };
    case 'undo': {
      const dec = { ...s.dec };
      delete dec[a.id];
      return { ...s, dec };
    }
    case 'clearDec':
      return { ...s, dec: {} };
    case 'ret':
      return { ...s, ret: { ...s.ret, [a.id]: a.v } };
    case 'retReset':
      return { ...s, ret: { ...RETD } };
    case 'req':
      return {
        ...s,
        sreq: [{ id: `SR-${String(s.sreq.length + 1).padStart(3, '0')}`, t: a.t, p: a.p }, ...s.sreq],
      };
    case 'role':
      return { ...s, role: a.id };
    case 'asRole':
      return { ...s, asRole: a.id };
    case 'areview':
      return { ...s, areview: !s.areview };
    case 'lane':
      return { ...s, mlane: a.id };
    case 'open':
      return { ...s, open: { ...s.open, [a.id]: a.v } };
    case 'sort': {
      const cur = s.sort[a.table];
      return {
        ...s,
        sort: { ...s.sort, [a.table]: { k: a.k, d: cur && cur.k === a.k ? (cur.d === 1 ? -1 : 1) : 1 } },
      };
    }
    case 'page':
      return { ...s, page: { ...s.page, [a.table]: a.n } };
    case 'resetPage': {
      const page = { ...s.page };
      delete page[a.table];
      return { ...s, page };
    }
  }
}

/** Table id used by each view's main list (page numbers reset when its filters change). */
export const VIEW_TABLE: Partial<Record<GovView, string>> = {
  data: 'ds',
  privacy: 'pc',
  audit: 'au',
  policy: 'pol',
};

export interface Gov {
  t: TFn;
  lang: Lang;
  /** Bilingual pick, with LTR isolates around ids and percentages in Arabic. */
  tx: (p: Bi) => string;
  view: GovView;
  sim: GovSim;
  stats: RefStats;
  comp: Record<string, [number, number]>;
  state: GState;
  dispatch: (a: Action) => void;
  filters: Filters;
  invalidFilters: FilterKey[];
  setFilter: (k: FilterKey, v: string) => void;
  resetFilters: () => void;
  drawer: Drawer | 'invalid' | null;
  openDrawer: (type: Drawer['type'], id: string, el?: HTMLElement | null) => void;
  closeDrawer: () => void;
  /** Screen-reader announcement (polite live region). */
  say: (msg: string) => void;
  /** Transient message for preview-only links. */
  notify: (msg: string) => void;
  restricted: boolean;
  insufficient: boolean;
  partial: boolean;
  ask: { kind: DecisionKind; id: string } | null;
  setAsk: (a: { kind: DecisionKind; id: string } | null) => void;
}

const Ctx = createContext<Gov | null>(null);
export const useGov = (): Gov => {
  const v = useContext(Ctx);
  if (!v) throw new Error('useGov must be used inside <GovProvider>');
  return v;
};

const ISOLATE = /([A-Z]{1,4}-[A-Z0-9-]*[A-Z0-9]|\d+%)/g;
export const isolateIds = (s: string): string => s.replace(ISOLATE, '\u2066$1\u2069');

/** Parsed drawer reference from the URL (`?dr=type:id`), validated against the fixtures by the caller. */
export function GovProvider({
  data,
  view,
  sim,
  drawer,
  notify,
  children,
}: {
  data: AssessmentDataset;
  view: GovView;
  sim: GovSim;
  drawer: Drawer | 'invalid' | null;
  notify?: (m: string) => void;
  children: ReactNode;
}) {
  const { t: tr, i18n } = useTranslation();
  const lang: Lang = i18n.language.startsWith('ar') ? 'ar' : 'en';
  const t: TFn = useCallback(
    (key, values) => (values ? tr(`governance.${key}`, values) : tr(`governance.${key}`)) as string,
    [tr],
  );
  const tx = useCallback((p: Bi) => (lang === 'ar' ? isolateIds(p[1]) : p[0]), [lang]);
  const [state, dispatch] = useReducer(reducer, undefined, initialState);
  const [params, setParams] = useSearchParams();
  const [live, setLive] = useState('');
  const [ask, setAsk] = useState<{ kind: DecisionKind; id: string } | null>(null);
  const stats = useMemo(() => referenceStats(data), [data]);
  const comp = useMemo(() => completeness(data), [data]);
  const { filters, invalid } = useMemo(() => sanitizeFilters(view, (k) => params.get(k)), [view, params]);

  const setFilter = useCallback(
    (k: FilterKey, v: string) => {
      const next = new URLSearchParams(params);
      if (!v || v === 'all') next.delete(k);
      else next.set(k, v);
      // Keep the URL clean: drop any other key of this view that was invalid.
      for (const key of FILTER_KEYS[view])
        if (!sanitizeFilters(view, (x) => next.get(x)).filters[key]) next.delete(key);
      const tbl = VIEW_TABLE[view];
      if (tbl) dispatch({ type: 'resetPage', table: tbl });
      setParams(next, { replace: true });
    },
    [params, setParams, view],
  );
  const resetFilters = useCallback(() => {
    const next = new URLSearchParams(params);
    for (const k of FILTER_KEYS[view]) next.delete(k);
    const tbl = VIEW_TABLE[view];
    if (tbl) dispatch({ type: 'resetPage', table: tbl });
    setParams(next, { replace: true });
  }, [params, setParams, view]);

  const openDrawer = useCallback(
    (type: Drawer['type'], id: string, el?: HTMLElement | null) => {
      // The modal layer remembers the focused element and returns focus to it when it closes.
      el?.focus();
      const next = new URLSearchParams(params);
      next.set('dr', `${type}:${id}`);
      setParams(next);
    },
    [params, setParams],
  );
  const closeDrawer = useCallback(() => {
    const next = new URLSearchParams(params);
    next.delete('dr');
    setParams(next, { replace: true });
  }, [params, setParams]);

  const value: Gov = {
    t,
    lang,
    tx,
    view,
    sim,
    stats,
    comp,
    state,
    dispatch,
    filters,
    invalidFilters: invalid,
    setFilter,
    resetFilters,
    drawer,
    openDrawer,
    closeDrawer,
    say: setLive,
    notify: notify ?? (() => undefined),
    restricted: sim === 'restricted',
    insufficient: sim === 'insufficient',
    partial: sim === 'partial',
    ask,
    setAsk,
  };
  return (
    <Ctx.Provider value={value}>
      {children}
      {createPortal(
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          data-testid="gv-live"
          style={VISUALLY_HIDDEN}
        >
          {live}
        </div>,
        document.body,
      )}
    </Ctx.Provider>
  );
}

const VISUALLY_HIDDEN: React.CSSProperties = {
  position: 'absolute',
  inlineSize: 1,
  blockSize: 1,
  overflow: 'hidden',
  clipPath: 'inset(50%)',
  whiteSpace: 'nowrap',
};
