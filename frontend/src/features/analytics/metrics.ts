/**
 * Phase 08 — Advanced Analytics: pure, descriptive metric layer.
 *
 * Typed port of the handoff reference (`reference/metrics.ts`), adapted to the shared Phase 07 dataset types.
 * Everything here is DESCRIPTIVE (counts, means, differences): no significance tests, no causal claims, no
 * predictions. Missing values are `null` (never 0). Aggregates stay UNROUNDED; views apply the single Phase 07
 * display rule (`fmt`: nearest whole point, halves away from zero) so Phase 06/07/08 always agree.
 *
 * ILLUSTRATIVE (not backend-confirmed): MIN_PAIRS, DEFAULT_REFERENCE, the 0–100 scale, the date-range pairing
 * rule and the skill-filter rule.
 */
import { avg, fmt } from '../assessments/model';
import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';

export { avg };

/** Fewer pairs than this => "small sample": shown and flagged, never hidden. Illustrative threshold. */
export const MIN_PAIRS = 3;
/** Illustrative reference level for skill gaps (slider range below). Not a standard. */
export const DEFAULT_REFERENCE = 70;
export const REFERENCE_RANGE = { min: 60, max: 85 } as const;
/** Fixed synthetic "today" so date presets are reproducible. */
export const SAMPLE_TODAY = '2026-12-11';
export const MONTHS = ['03', '04', '05', '06', '07', '08', '09', '10', '11', '12'].map((m) => `2026-${m}`);
export const MAX_PROGRAMS = 4;
export const MIN_PROGRAMS = 2;
export const MAX_COHORTS = 3;

export type DatePreset = 'all' | 'd90' | 'h1' | 'h2' | 'custom';

export interface Filters {
  datePreset: DatePreset;
  dateFrom: string;
  dateTo: string;
  programId: string;
  cohort: string;
  skill: string;
  query: string;
}

export const NO_FILTERS: Filters = {
  datePreset: 'all',
  dateFrom: '',
  dateTo: '',
  programId: '',
  cohort: '',
  skill: '',
  query: '',
};

export const hasFilters = (f: Filters, ignoreProgram = false): boolean =>
  f.datePreset !== 'all' ||
  (!ignoreProgram && f.programId !== '') ||
  f.cohort !== '' ||
  f.skill !== '' ||
  f.query.trim() !== '';

function addDays(iso: string, k: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + k);
  return d.toISOString().slice(0, 10);
}

export function dateRange(f: Pick<Filters, 'datePreset' | 'dateFrom' | 'dateTo'>, today = SAMPLE_TODAY) {
  switch (f.datePreset) {
    case 'd90':
      return { from: addDays(today, -90), to: today };
    case 'h1':
      return { from: '2026-01-01', to: '2026-06-30' };
    case 'h2':
      return { from: '2026-07-01', to: '2026-12-31' };
    case 'custom':
      return { from: f.dateFrom, to: f.dateTo };
    default:
      return { from: '', to: '' };
  }
}

const inRange = (d: string | null, r: { from: string; to: string }): boolean =>
  !!d && (!r.from || d >= r.from) && (!r.to || d <= r.to);

export interface ScopedSkill {
  k: SkillKey;
  pre: number | null;
  post: number | null;
}

export interface ScopedEnrolment {
  ref: string;
  programId: string;
  cohort: CohortKey;
  progress: number;
  pre: number | null;
  post: number | null;
  preDate: string | null;
  postDate: string | null;
  /** Pre recorded (in range), post missing, and the program is active. */
  awaiting: boolean;
  skills: ScopedSkill[];
}

/**
 * Filtering rules (all illustrative):
 *  - Program / cohort / search select ENROLMENTS, so denominators are enrolments in scope.
 *  - The date range gates each ASSESSMENT by its own date: a value outside the range becomes missing, so a PAIR
 *    needs both assessments in range.
 *  - A skill filter keeps enrolments whose program teaches the skill and replaces the overall pre/post by that
 *    skill's pre/post.
 *  - Program comparison ignores the global program filter (its own selection replaces it).
 */
export function scope(data: AssessmentDataset, f: Filters, ignoreProgramFilter = false): ScopedEnrolment[] {
  const range = dateRange(f);
  const q = f.query.trim().toLowerCase();
  const out: ScopedEnrolment[] = [];
  for (const e of data.enrolments) {
    const prog = data.programs.find((p) => p.id === e.programId);
    if (!prog) continue;
    if (!ignoreProgramFilter && f.programId && e.programId !== f.programId) continue;
    if (f.cohort && e.cohort !== f.cohort) continue;
    if (q) {
      const hay = [
        e.participantRef,
        prog.en,
        prog.ar,
        ...data.cohorts[e.cohort].names,
        ...prog.skills.flatMap((k) => data.skills[k]),
      ]
        .join(' ')
        .toLowerCase();
      if (!hay.includes(q)) continue;
    }
    let pre = e.pre;
    let post = e.post;
    if (f.skill) {
      const s = e.skills.find((x) => x.k === f.skill);
      if (!s) continue;
      pre = s.pre;
      post = s.post;
    }
    const preIn = pre !== null && inRange(e.preDate, range);
    const postIn = post !== null && inRange(e.postDate, range);
    out.push({
      ref: e.participantRef,
      programId: e.programId,
      cohort: e.cohort,
      progress: e.progress,
      pre: preIn ? pre : null,
      post: postIn ? post : null,
      preDate: preIn ? e.preDate : null,
      postDate: postIn ? e.postDate : null,
      awaiting: e.pre !== null && e.post === null && prog.status === 'active' && preIn,
      skills: e.skills.map((x) => ({ k: x.k, pre: preIn ? x.pre : null, post: postIn ? x.post : null })),
    });
  }
  return out;
}

const pct = (a: number, b: number): number | null => (b ? Math.round((a / b) * 100) : null);

export interface Aggregate {
  /** Enrolments in scope (denominator for coverage). */
  n: number;
  withPre: number;
  withPost: number;
  pairs: number;
  awaiting: number;
  finished: number;
  /** Means over PAIRS only, so both describe the same people. */
  preAvg: number | null;
  postAvg: number | null;
  /** Mean of (post − pre) over pairs. */
  change: number | null;
  progressAvg: number | null;
  pairedCoverage: number | null;
  preCoverage: number | null;
  preScores: number[];
  postScores: number[];
  changes: number[];
}

export function aggregate(es: readonly ScopedEnrolment[]): Aggregate {
  const pairs = es.filter((e) => e.pre !== null && e.post !== null);
  const withPre = es.filter((e) => e.pre !== null);
  return {
    n: es.length,
    withPre: withPre.length,
    withPost: es.filter((e) => e.post !== null).length,
    pairs: pairs.length,
    awaiting: es.filter((e) => e.awaiting).length,
    finished: es.filter((e) => e.progress >= 100).length,
    preAvg: avg(pairs.map((e) => e.pre)),
    postAvg: avg(pairs.map((e) => e.post)),
    change: avg(pairs.map((e) => (e.post as number) - (e.pre as number))),
    progressAvg: avg(es.map((e) => e.progress)),
    pairedCoverage: pct(pairs.length, es.length),
    preCoverage: pct(withPre.length, es.length),
    preScores: withPre.map((e) => e.pre as number),
    postScores: es.filter((e) => e.post !== null).map((e) => e.post as number),
    changes: pairs.map((e) => (e.post as number) - (e.pre as number)),
  };
}

/** 0 pairs is NOT a zero value; a small sample is NOT unavailable. */
export type SampleState = 'none' | 'small' | 'ok';
export const sampleState = (pairs: number, min = MIN_PAIRS): SampleState =>
  pairs === 0 ? 'none' : pairs < min ? 'small' : 'ok';

export interface SkillLevel {
  pre: number | null;
  post: number | null;
  nPre: number;
  nPost: number;
  /** Mean of the chosen basis. */
  level: number | null;
  n: number;
  /** reference − level (positive = below the illustrative reference). */
  gap: number | null;
}

export function skillLevel(
  es: readonly ScopedEnrolment[],
  skill: SkillKey,
  basis: 'pre' | 'post',
  reference = DEFAULT_REFERENCE,
): SkillLevel {
  const pre: number[] = [];
  const post: number[] = [];
  for (const e of es)
    for (const x of e.skills)
      if (x.k === skill) {
        if (x.pre !== null) pre.push(x.pre);
        if (x.post !== null) post.push(x.post);
      }
  const vals = basis === 'pre' ? pre : post;
  const level = avg(vals);
  return {
    pre: avg(pre),
    post: avg(post),
    nPre: pre.length,
    nPost: post.length,
    level,
    n: vals.length,
    gap: level === null ? null : reference - level,
  };
}

export interface MonthBucket {
  pre: number[];
  post: number[];
}

/** Records per calendar month (pre by pre date, post by post date). Only scored records are counted. */
export function monthly(es: readonly ScopedEnrolment[], months: readonly string[] = MONTHS) {
  const m: Record<string, MonthBucket> = {};
  for (const k of months) m[k] = { pre: [], post: [] };
  for (const e of es) {
    if (e.pre !== null && e.preDate) m[e.preDate.slice(0, 7)]?.pre.push(e.pre);
    if (e.post !== null && e.postDate) m[e.postDate.slice(0, 7)]?.post.push(e.post);
  }
  return m;
}

export const CHANGE_BINS: readonly { id: string; lo: number; hi: number }[] = [
  { id: '<0', lo: -Infinity, hi: -1 },
  { id: '0–4', lo: 0, hi: 4 },
  { id: '5–9', lo: 5, hi: 9 },
  { id: '10–14', lo: 10, hi: 14 },
  { id: '15–19', lo: 15, hi: 19 },
  { id: '20+', lo: 20, hi: Infinity },
];

/** Per-pair change counted into bands of the rounded difference. */
export const changeDistribution = (changes: readonly number[]): number[] =>
  CHANGE_BINS.map((b) => changes.filter((c) => fmt(c) >= b.lo && fmt(c) <= b.hi).length);

export const SCORE_BINS: readonly [number, number][] = [
  [30, 39],
  [40, 49],
  [50, 59],
  [60, 69],
  [70, 79],
  [80, 89],
  [90, 100],
];

export const scoreDistribution = (scores: readonly number[]): number[] =>
  SCORE_BINS.map(([lo, hi]) => scores.filter((v) => v >= lo && v <= hi).length);

/** Groups scoped enrolments by program or cohort, keeping data order and dropping empty groups. */
export function groupBy(
  es: readonly ScopedEnrolment[],
  keys: readonly string[],
  of: (e: ScopedEnrolment) => string,
) {
  return keys
    .map((id) => {
      const rows = es.filter((e) => of(e) === id);
      return { id, rows, agg: aggregate(rows) };
    })
    .filter((g) => g.rows.length > 0);
}

export const byProgram = (data: AssessmentDataset, es: readonly ScopedEnrolment[]) =>
  groupBy(
    es,
    data.programs.map((p) => p.id),
    (e) => e.programId,
  );

export const byCohort = (data: AssessmentDataset, es: readonly ScopedEnrolment[]) =>
  groupBy(es, Object.keys(data.cohorts), (e) => e.cohort);

/** Min/max of the values that DISPLAY as positive (rounded > 0): the gold heat scale is anchored on them. */
export function heatBounds(values: readonly number[]): { min: number | null; max: number | null } {
  const pos = values.filter((v) => fmt(v) > 0);
  return pos.length ? { min: Math.min(...pos), max: Math.max(...pos) } : { min: null, max: null };
}

/**
 * One-decimal display rounding for detailed tables and tooltips (halves away from zero). Calculations always keep full
 * precision; this is applied only when a value is shown. Summary cards and high-level chart labels use `fmt` (whole).
 */
export const round1 = (v: number): number => {
  const r = (Math.sign(v) * Math.round(Math.abs(v) * 10 + 1e-9)) / 10;
  return r === 0 ? 0 : r;
};
export const fmt1 = (v: number | null | undefined): string =>
  v === null || v === undefined ? '—' : round1(v).toFixed(1);
export const signed1 = (v: number | null | undefined): string => {
  if (v === null || v === undefined) return '—';
  const r = round1(v);
  return `${r > 0 ? '+' : r < 0 ? '−' : ''}${Math.abs(r).toFixed(1)}`;
};
