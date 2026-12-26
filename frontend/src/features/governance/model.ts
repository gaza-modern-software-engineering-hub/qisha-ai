/**
 * Governance view-model logic (development preview). Pure and deterministic: no React, no I/O, no clock.
 * Counts come from the assessments dataset or from the isolated governance fixtures, never from literals in views.
 * Nothing here approves, enforces, stores or sends anything.
 */
import type { AssessmentDataset } from '../assessments/types';
import {
  BDEP,
  DSET,
  ECAT,
  EVENTS,
  FIND,
  IMPS,
  MREG,
  ODEC,
  PCAT,
  PCATS,
  PERM,
  PGRP,
  POLS,
  ROLES,
  RETN,
  RVQ,
  SENS,
} from './fixtures/data';
import { DATA_CATEGORY } from './fixtures/vocab';
import type {
  AuditEvent,
  Bi,
  DatasetRec,
  GovSim,
  GovView,
  LevelKey,
  PermRec,
  PolicyRec,
  PrivacyCategory,
  RoleRec,
  Simulated,
  StatusKey,
} from './types';

export const GOV_VIEWS: GovView[] = ['overview', 'data', 'privacy', 'access', 'model', 'audit', 'policy'];
export const GOV_SIMS: GovSim[] = [
  'ready',
  'loading',
  'empty',
  'error',
  'noresults',
  'insufficient',
  'partial',
  'restricted',
  'unavailable',
  'pending',
];

/** Bilingual pick. */
export const pick = (p: Bi, lang: 'en' | 'ar'): string => (lang === 'ar' ? p[1] : p[0]);

/** Percent with 0 or 1 decimals; an empty denominator is "not computable" (null), never 0. */
export const pct0 = (a: number, b: number): string | null => (b ? `${Math.round((a / b) * 100)}%` : null);
export const pct1 = (a: number, b: number): string | null =>
  b ? `${(Math.round((a / b) * 1000) / 10).toFixed(1)}%` : null;

/* ---------- reference values, derived from the approved synthetic assessment dataset ---------- */
export interface RefStats {
  programs: number;
  cohorts: number;
  participants: number;
  /** Participants who appear in more than one enrolment (not duplicates). */
  multiEnrolled: number;
  enrolments: number;
  records: number;
  completedRecords: number;
  preCompleted: number;
  postCompleted: number;
  pairs: number;
  awaitingPost: number;
  withoutPre: number;
  slots: number;
  slotsScored: number;
}

export function referenceStats(data: AssessmentDataset): RefStats {
  const progs = new Map(data.programs.map((p) => [p.id, p]));
  let slots = 0;
  let slotsScored = 0;
  for (const e of data.enrolments) {
    for (const k of progs.get(e.programId)?.skills ?? []) {
      slots += 1;
      const s = e.skills.find((x) => x.k === k);
      if (s && (s.pre !== null || s.post !== null)) slotsScored += 1;
    }
  }
  const perPar = new Map<string, number>();
  for (const e of data.enrolments) perPar.set(e.participantRef, (perPar.get(e.participantRef) ?? 0) + 1);
  const multi = [...perPar.values()].filter((n) => n > 1).length;
  const pre = data.enrolments.filter((e) => e.pre !== null);
  return {
    programs: data.programs.length,
    cohorts: Object.keys(data.cohorts).length,
    participants: new Set(data.enrolments.map((e) => e.participantRef)).size,
    multiEnrolled: multi,
    enrolments: data.enrolments.length,
    records: data.records.length,
    completedRecords: data.records.filter((r) => r.score !== null).length,
    preCompleted: pre.length,
    postCompleted: data.enrolments.filter((e) => e.post !== null).length,
    pairs: data.enrolments.filter((e) => e.pre !== null && e.post !== null).length,
    awaitingPost: pre.filter((e) => e.post === null).length,
    withoutPre: data.enrolments.length - pre.length,
    slots,
    slotsScored,
  };
}

/** Fields recorded / fields tracked per dataset. Missing is never zero. Basis text lives in vocab.COMPLETENESS_BASIS. */
export function completeness(data: AssessmentDataset): Record<string, [number, number]> {
  const r = referenceStats(data);
  const e = data.enrolments;
  return {
    'DS-01': [
      data.programs.reduce((a, p) => a + 2 + (p.start ? 1 : 0) + (p.end ? 1 : 0), 0),
      data.programs.length * 4,
    ],
    'DS-02': [r.cohorts * 2, r.cohorts * 2],
    'DS-03': [r.participants, r.participants],
    'DS-04': [
      e.filter((x) => x.pre !== null).length +
        e.filter((x) => x.post !== null).length +
        e.filter((x) => Number.isFinite(x.progress)).length,
      e.length * 3,
    ],
    'DS-05': [r.completedRecords, r.records],
    'DS-06': [r.slotsScored, r.slots],
  };
}

/** Record counts the dataset inventory should show, from the data: used to reconcile the fixture's own counts. */
export function datasetCounts(data: AssessmentDataset): Record<string, number> {
  const r = referenceStats(data);
  return {
    'DS-01': r.programs,
    'DS-02': r.cohorts,
    'DS-03': r.participants,
    'DS-04': r.enrolments,
    'DS-05': r.records,
    'DS-06': r.slots,
    'DS-07': IMPS.length,
  };
}

/* ---------- indexes, duplicates and references ---------- */
export interface Index<T> {
  map: Map<string, T>;
  duplicates: string[];
}
/** First occurrence wins; repeated ids are reported, never merged or silently overwritten. */
export function buildIndex<T extends { id: string }>(list: readonly T[]): Index<T> {
  const map = new Map<string, T>();
  const duplicates: string[] = [];
  for (const x of list) {
    if (map.has(x.id)) duplicates.push(x.id);
    else map.set(x.id, x);
  }
  return { map, duplicates };
}

export const DS_INDEX = buildIndex(DSET);
export const PC_INDEX = buildIndex(PCAT);
export const EV_INDEX = buildIndex(EVENTS);
export const ROLE_INDEX = buildIndex(ROLES);
export const PERM_INDEX = buildIndex(PERM);
export const POL_INDEX = buildIndex(POLS);
export const RV_INDEX = buildIndex(RVQ);
export const MDL_INDEX = buildIndex(MREG);

export interface IntegrityIssue {
  code: 'duplicate_id' | 'dangling_ref' | 'bad_level';
  where: string;
  id: string;
}

/** Handoff pseudo-references that deliberately do not resolve to a record (documented limitation). */
export const ABSTRACT_REF = /^(ROLE-|PERM-P|MDL-ALL|RT-ALL|RPT-S-|REC-P-)/;

/** Cross-reference check over the fixtures. A clean fixture returns []. */
export function checkIntegrity(): IntegrityIssue[] {
  const out: IntegrityIssue[] = [];
  const dupes: [string, Index<{ id: string }>][] = [
    ['DSET', DS_INDEX],
    ['PCAT', PC_INDEX],
    ['EVENTS', EV_INDEX],
    ['ROLES', ROLE_INDEX],
    ['PERM', PERM_INDEX],
    ['POLS', POL_INDEX],
    ['RVQ', RV_INDEX],
    ['MREG', MDL_INDEX],
  ];
  for (const [where, ix] of dupes)
    for (const id of ix.duplicates) out.push({ code: 'duplicate_id', where, id });
  const batches = new Set(IMPS.map((m) => m.id));
  const resolvable = new Set<string>([
    ...DSET.map((d) => d.id),
    ...batches,
    ...POLS.map((p) => p.id),
    ...MREG.map((m) => m.id),
    ...FIND.map((f) => f.id),
    ...RETN.map((r) => r.id),
  ]);
  const external = new Set<string>([...ODEC.map((o) => o[0]), ...BDEP.map((b) => b[0])]);
  const ok = (ref: string) => resolvable.has(ref) || external.has(ref) || ABSTRACT_REF.test(ref);
  for (const d of DSET)
    for (const s of d.src) if (!batches.has(s)) out.push({ code: 'dangling_ref', where: d.id, id: s });
  for (const e of EVENTS) {
    if (!ok(e.tg)) out.push({ code: 'dangling_ref', where: e.id, id: e.tg });
    if (!ROLE_INDEX.map.has(e.ar)) out.push({ code: 'dangling_ref', where: e.id, id: e.ar });
  }
  for (const p of PERM) {
    if (p.lv.length !== ROLES.length || !/^[xavern]+$/.test(p.lv))
      out.push({ code: 'bad_level', where: p.id, id: p.lv });
  }
  for (const c of PCAT)
    if (c.sens !== null && !(c.sens in SENS)) out.push({ code: 'dangling_ref', where: c.id, id: c.sens });
  for (const p of POLS)
    for (const dep of p.dep) if (!ok(dep)) out.push({ code: 'dangling_ref', where: p.id, id: dep });
  for (const r of RVQ) if (!ok(r.ref)) out.push({ code: 'dangling_ref', where: r.id, id: r.ref });
  return out;
}

/* ---------- list helpers ---------- */
export const matches = (q: string, hay: string[]): boolean => {
  const n = q.trim().toLowerCase();
  return !n || hay.join(' ').toLowerCase().includes(n);
};

export interface SortState {
  k: string;
  d: 1 | -1;
}
export function sortRows<T>(
  rows: readonly T[],
  key: (r: T) => string | number,
  d: 1 | -1,
  lang: 'en' | 'ar',
): T[] {
  const coll = new Intl.Collator(lang);
  return [...rows].sort((a, b) => {
    const x = key(a);
    const y = key(b);
    if (typeof x === 'string' && typeof y === 'string') return coll.compare(x, y) * d;
    return (x < y ? -1 : x > y ? 1 : 0) * d;
  });
}

export interface Page<T> {
  rows: T[];
  page: number;
  pages: number;
  from: number;
  to: number;
  total: number;
}
/** The page number is clamped after filtering, so a stale page can never show an empty slice. */
export function paginate<T>(rows: readonly T[], page: number, size: number): Page<T> {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const p = Math.min(Math.max(1, Number.isFinite(page) ? Math.trunc(page) : 1), pages);
  const from = rows.length ? (p - 1) * size + 1 : 0;
  const to = Math.min(rows.length, p * size);
  return { rows: rows.slice((p - 1) * size, p * size), page: p, pages, from, to, total: rows.length };
}

/* ---------- filters (URL-backed, validated) ---------- */
export type FilterKey = 'q' | 'c' | 's' | 'm' | 'p' | 'sn' | 'g' | 'rq';
export type Filters = Partial<Record<FilterKey, string>>;

export const REVIEW_STATES: Record<'data' | 'audit' | 'policy', StatusKey[]> = {
  data: ['reviewed', 'review', 'attention', 'pending'],
  audit: ['pending', 'review', 'reviewed', 'attention', 'na'],
  policy: ['proposed', 'pending', 'review', 'notconf'],
};
export const auditModules = (): string[] => [...new Set(EVENTS.map((e) => e.mod))];
export const auditMonths = (): string[] => [...new Set(EVENTS.map((e) => e.ts.slice(0, 7)))].sort().reverse();

/** Allowed values per view and key. Search text is free (capped); everything else must be a known value. */
export function allowedValues(view: GovView, key: FilterKey): string[] | null {
  if (key === 'q') return null;
  const t: Partial<Record<GovView, Partial<Record<FilterKey, string[]>>>> = {
    data: { c: Object.keys(DATA_CATEGORY), s: REVIEW_STATES.data },
    privacy: { sn: [...Object.keys(SENS), 'none'] },
    access: { g: Object.keys(PGRP) },
    audit: {
      c: ECAT.map((c) => c[0]),
      m: auditModules(),
      s: REVIEW_STATES.audit,
      p: auditMonths(),
    },
    policy: { c: Object.keys(PCATS), s: REVIEW_STATES.policy, rq: ['open', 'done'] },
  };
  return t[view]?.[key] ?? [];
}
export const FILTER_KEYS: Record<GovView, FilterKey[]> = {
  overview: [],
  data: ['q', 'c', 's'],
  privacy: ['q', 'sn'],
  access: ['q', 'g'],
  model: [],
  audit: ['q', 'c', 'm', 's', 'p'],
  policy: ['q', 'c', 's', 'rq'],
};

/** Unknown values fall back to "all" (absent) and are reported so the page can say so; they are never trusted. */
export function sanitizeFilters(
  view: GovView,
  get: (k: string) => string | null,
): { filters: Filters; invalid: FilterKey[] } {
  const filters: Filters = {};
  const invalid: FilterKey[] = [];
  for (const k of FILTER_KEYS[view]) {
    const raw = get(k);
    if (raw === null || raw === '' || raw === 'all') continue;
    if (k === 'q') {
      const q = raw.slice(0, 80);
      if (q.trim()) filters.q = q;
      continue;
    }
    if (allowedValues(view, k)?.includes(raw)) filters[k] = raw;
    else invalid.push(k);
  }
  return { filters, invalid };
}

export const hasActiveFilters = (f: Filters): boolean => Object.values(f).some((v) => v && v !== 'all');

/** A detail-panel reference from the URL: `type:id`. An unknown type or id is invalid, never guessed. */
export function parseDrawer(
  raw: string | null,
): { type: 'ds' | 'pc' | 'ev' | 'role' | 'perm' | 'pol' | 'rv' | 'mdl'; id: string } | 'invalid' | null {
  if (!raw) return null;
  const i = raw.indexOf(':');
  if (i < 1) return 'invalid';
  const type = raw.slice(0, i);
  const id = raw.slice(i + 1);
  if (!['ds', 'pc', 'ev', 'role', 'perm', 'pol', 'rv', 'mdl'].includes(type)) return 'invalid';
  const ok = drawerExists(type as 'ds', id);
  return ok ? { type: type as 'ds', id } : 'invalid';
}
export function drawerExists(
  type: 'ds' | 'pc' | 'ev' | 'role' | 'perm' | 'pol' | 'rv' | 'mdl',
  id: string,
): boolean {
  switch (type) {
    case 'ds':
      return DS_INDEX.map.has(id);
    case 'pc':
      return PC_INDEX.map.has(id);
    case 'ev':
      return EV_INDEX.map.has(id);
    case 'role':
      return ROLE_INDEX.map.has(id);
    case 'pol':
      return POL_INDEX.map.has(id);
    case 'rv':
      return RV_INDEX.map.has(id);
    case 'mdl':
      return MDL_INDEX.map.has(id);
    case 'perm': {
      const [p, r] = id.split('.');
      return PERM_INDEX.map.has(p ?? '') && ROLE_INDEX.map.has(r ?? '');
    }
  }
}

/* ---------- view filters ---------- */
export function filterDatasets(
  f: Filters,
  nameOf: (d: DatasetRec) => string,
  catOf: (d: DatasetRec) => string,
) {
  return DSET.filter(
    (d) =>
      (!f.c || d.cat === f.c) &&
      (!f.s || d.st === f.s) &&
      matches(f.q ?? '', [d.id, nameOf(d), catOf(d), d.src.join(' ')]),
  );
}
export function filterCategories(
  f: Filters,
  nameOf: (c: PrivacyCategory) => string,
  exOf: (c: PrivacyCategory) => string,
) {
  return PCAT.filter(
    (c) =>
      (!f.sn || c.sens === f.sn || (f.sn === 'none' && c.sens === null)) &&
      matches(f.q ?? '', [c.id, nameOf(c), exOf(c)]),
  );
}
export function filterPolicies(
  f: Filters,
  nameOf: (p: PolicyRec) => string,
  catOf: (p: PolicyRec) => string,
) {
  return POLS.filter(
    (p) =>
      (!f.c || p.cat === f.c) && (!f.s || p.st === f.s) && matches(f.q ?? '', [p.id, nameOf(p), catOf(p)]),
  );
}
export function filterEvents(
  f: Filters,
  names: {
    title: (e: AuditEvent) => string;
    cat: (e: AuditEvent) => string;
    role: (e: AuditEvent) => string;
  },
  restricted = false,
) {
  return EVENTS.filter(
    (e) =>
      (!f.c || e.cat === f.c) &&
      (!f.m || e.mod === f.m) &&
      (!f.s || e.st === f.s) &&
      (!f.p || e.ts.slice(0, 7) === f.p) &&
      matches(
        f.q ?? '',
        restricted
          ? [e.id, names.title(e), names.cat(e), e.tg]
          : [e.id, names.title(e), names.cat(e), e.tg, e.ac, names.role(e)],
      ),
  );
}
export function filterPermissions(
  f: Filters,
  nameOf: (p: PermRec) => string,
  groupOf: (p: PermRec) => string,
) {
  return PERM.filter((p) => (!f.g || p.g === f.g) && matches(f.q ?? '', [nameOf(p), groupOf(p)]));
}

/* ---------- permissions (proposed, illustrative; NOT an authorization contract) ---------- */
export const levelOf = (p: PermRec, roleIndex: number): LevelKey => {
  const c = p.lv.charAt(roleIndex);
  return (['x', 'a', 'v', 'e', 'r', 'n'] as const).find((l) => l === c) ?? 'n';
};
/** Unknown or missing level letters resolve to "Not configured", i.e. treated as no access, never as a grant. */
export const grantsAnything = (l: LevelKey): boolean => l !== 'x' && l !== 'n';
export function levelCounts(roleIndex: number): Record<LevelKey, number> {
  const c: Record<LevelKey, number> = { x: 0, a: 0, v: 0, e: 0, r: 0, n: 0 };
  for (const p of PERM) c[levelOf(p, roleIndex)] += 1;
  return c;
}
export const reportTypeAccess = (role: RoleRec): number => {
  const i = ROLES.indexOf(role);
  return PERM.filter((p) => p.g === 'rep').filter((p) => grantsAnything(levelOf(p, i))).length;
};
export const reportTypeTotal = (): number => PERM.filter((p) => p.g === 'rep').length;

/* ---------- simulated review decisions (local, reversible, non-persistent) ---------- */
export type Decisions = Record<string, Simulated>;
/** Open items = queue items with no simulated decision. A simulation never changes `st` of any item. */
export const openReviewItems = (dec: Decisions) => RVQ.filter((r) => !dec[r.id]);
export const ownerDecisionCount = (): number => ODEC.length;

/** Value shown for a status after a simulation: the real status is untouched and the simulation is shown beside it. */
export const effectiveStatus = (st: StatusKey): StatusKey => st;

/** Status a participant-level or restricted view may show. Restricted never reveals counts or actors. */
export const isRestricted = (sim: GovSim): boolean => sim === 'restricted';
export const isInsufficient = (sim: GovSim): boolean => sim === 'insufficient';
export const isPartial = (sim: GovSim): boolean => sim === 'partial';

/** Per-cell model-register status. Everything keeps its base status except two documented exceptions in the handoff. */
export const cellStatus = (model: string, field: string, base: StatusKey): StatusKey => {
  if (model === 'MDL-R' && field === 'ver') return 'proposed';
  if (model === 'MDL-E' && field === 'xpl') return 'unavailable';
  return base;
};
