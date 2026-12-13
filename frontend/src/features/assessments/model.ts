/**
 * Pure derivation for the Assessments views. Everything here is DESCRIPTIVE (plain averages and
 * difference = post − pre). A missing score is null and is never treated as 0.
 */
import { paginate, PAGE_SIZE } from '../training/model';
import type {
  AssessmentDataset,
  AssessmentProgram,
  AssessmentRecord,
  AssessmentStatus,
  CohortKey,
  Enrolment,
  RecordFilters,
  SkillKey,
} from './types';

export { paginate, PAGE_SIZE };

/**
 * Unrounded mean that ignores missing values (null → skipped, never 0). Values are rounded only for display
 * (see `fmt`), so a displayed change can differ by 1 from the difference of two displayed averages.
 */
export function avg(values: readonly (number | null | undefined)[]): number | null {
  const v = values.filter((x): x is number => x !== null && x !== undefined);
  return v.length ? v.reduce((s, x) => s + x, 0) / v.length : null;
}

/** Display rounding: nearest whole point, halves away from zero. Single rule used everywhere. */
export const fmt = (n: number): number => Math.sign(n) * Math.round(Math.abs(n));

const STATUS_ORDER: Record<AssessmentStatus, number> = { done: 0, wait: 1, sched: 2 };

export const NO_FILTERS: RecordFilters = { q: '', type: 'all', status: 'all', prog: 'all', coh: 'all' };

export const getProgram = (d: AssessmentDataset, id: string | undefined): AssessmentProgram | undefined =>
  d.programs.find((p) => p.id === id);

export const getRecord = (d: AssessmentDataset, id: string | undefined): AssessmentRecord | undefined =>
  d.records.find((r) => r.id === id);

export const getEnrolment = (
  d: AssessmentDataset,
  participantRef: string | undefined,
  programId: string | undefined,
): Enrolment | undefined =>
  d.enrolments.find((e) => e.participantRef === participantRef && e.programId === programId);

export const enrolmentsFor = (d: AssessmentDataset, participantRef: string): Enrolment[] =>
  d.enrolments.filter((e) => e.participantRef === participantRef);

export const participantRefs = (d: AssessmentDataset): string[] =>
  [...new Set(d.enrolments.map((e) => e.participantRef))].sort();

/** An enrolment is a complete pair only when both scores exist. */
export const isPair = (e: Enrolment): boolean => e.pre !== null && e.post !== null;
export const pairs = (d: AssessmentDataset, keep?: (e: Enrolment) => boolean): Enrolment[] =>
  d.enrolments.filter((e) => isPair(e) && (!keep || keep(e)));

/** Descriptive difference (post − pre); null when either score is missing. */
export const change = (pre: number | null, post: number | null): number | null =>
  pre === null || post === null ? null : post - pre;

export const signed = (n: number): string => `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n)}`;

/** Records sorted: completed first (newest first), then awaiting, then scheduled. */
export function sortedRecords(d: AssessmentDataset): AssessmentRecord[] {
  return [...d.records].sort((a, b) => {
    if (a.status !== b.status) return STATUS_ORDER[a.status] - STATUS_ORDER[b.status];
    const x = a.date ?? '';
    const y = b.date ?? '';
    if (x !== y) return x < y ? 1 : -1;
    return a.id < b.id ? -1 : 1;
  });
}

export function filterRecords(d: AssessmentDataset, f: RecordFilters): AssessmentRecord[] {
  const q = f.q.trim().toLowerCase();
  return sortedRecords(d).filter((r) => {
    if (f.type !== 'all' && r.type !== f.type) return false;
    if (f.status !== 'all' && r.status !== f.status) return false;
    if (f.prog !== 'all' && r.programId !== f.prog) return false;
    if (f.coh !== 'all' && r.cohort !== f.coh) return false;
    if (!q) return true;
    const p = getProgram(d, r.programId);
    return `${r.participantRef} ${r.id} ${p?.en ?? ''} ${p?.ar ?? ''}`.toLowerCase().includes(q);
  });
}

/** Cohorts offered by the cohort filter: limited to the selected program. */
export const cohortOptions = (d: AssessmentDataset, prog: string): CohortKey[] =>
  (Object.keys(d.cohorts) as CohortKey[]).filter((c) => prog === 'all' || d.cohorts[c].programId === prog);

export interface ProgramGroup {
  program: AssessmentProgram;
  n: number;
  pre: number;
  post: number;
  /** Mean of each pair's own difference (not the difference of the two averages). */
  change: number;
}

/** Average pre/post per program, only for programs that have at least one complete pair. */
export function programGroups(d: AssessmentDataset): ProgramGroup[] {
  return d.programs
    .map((program) => {
      const es = pairs(d, (e) => e.programId === program.id);
      return {
        program,
        n: es.length,
        pre: avg(es.map((e) => e.pre)),
        post: avg(es.map((e) => e.post)),
        change: avg(es.map((e) => change(e.pre, e.post))),
      };
    })
    .filter((g): g is ProgramGroup => g.n > 0 && g.pre !== null && g.post !== null && g.change !== null);
}

export interface PairingStatus {
  total: number;
  paired: number;
  awaiting: number;
  notStarted: number;
  pre: number | null;
  post: number | null;
  change: number | null;
}

export function pairingStatus(d: AssessmentDataset): PairingStatus {
  const ps = pairs(d);
  const pre = avg(ps.map((e) => e.pre));
  const post = avg(ps.map((e) => e.post));
  return {
    total: d.enrolments.length,
    paired: ps.length,
    awaiting: d.enrolments.filter((e) => e.pre !== null && e.post === null).length,
    notStarted: d.enrolments.filter((e) => e.pre === null).length,
    pre,
    post,
    change: avg(ps.map((e) => change(e.pre, e.post))),
  };
}

export const completedRecords = (d: AssessmentDataset): number =>
  d.records.filter((r) => r.status === 'done').length;

/** The matching pre/post record of the same enrolment. */
export const counterpart = (d: AssessmentDataset, r: AssessmentRecord): AssessmentRecord | undefined =>
  d.records.find(
    (x) => x.participantRef === r.participantRef && x.programId === r.programId && x.type !== r.type,
  );

export const dayDiff = (a: string, b: string): number =>
  Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 864e5);

export interface JourneyPoint {
  date: string;
  value: number;
  type: 'pre' | 'post';
  programId: string;
}

export function journeyPoints(es: readonly Enrolment[]): JourneyPoint[] {
  const pts: JourneyPoint[] = [];
  for (const e of es) {
    if (e.pre !== null && e.preDate)
      pts.push({ date: e.preDate, value: e.pre, type: 'pre', programId: e.programId });
    if (e.post !== null && e.postDate)
      pts.push({ date: e.postDate, value: e.post, type: 'post', programId: e.programId });
  }
  return pts;
}

/** Enrolments that can be compared or that are awaiting a post-assessment (a pre-assessment exists). */
export const comparisonOptions = (d: AssessmentDataset): Enrolment[] =>
  d.enrolments.filter((e) => e.pre !== null);

export interface SkillStat {
  n: number;
  pre: number | null;
  post: number | null;
  /** Mean of per-pair differences for this skill (unrounded). */
  delta: number | null;
}

export function skillStat(es: readonly Enrolment[], key: SkillKey): SkillStat {
  const a: number[] = [];
  const b: number[] = [];
  for (const e of es)
    for (const s of e.skills)
      if (s.k === key && s.pre !== null && s.post !== null) {
        a.push(s.pre);
        b.push(s.post);
      }
  return { n: a.length, pre: avg(a), post: avg(b), delta: avg(a.map((x, i) => b[i] - x)) };
}

/** Skills that have paired data for the given pairs, in a stable order. */
export function skillKeysIn(d: AssessmentDataset, es: readonly Enrolment[]): SkillKey[] {
  return (Object.keys(d.skills) as SkillKey[]).filter((k) => skillStat(es, k).n > 0);
}

export interface HeatCell {
  delta: number;
  n: number;
}
export interface Heatmap {
  cohorts: CohortKey[];
  skills: SkillKey[];
  cells: (HeatCell | null)[][];
  /** Smallest positive and largest change among the cells shown (gold scale domain). */
  min: number | null;
  max: number | null;
}

/** Cohort × skill average change over the pairs in scope. A cell with no pairs is null ("no data"). */
export function heatmap(d: AssessmentDataset, base: readonly Enrolment[]): Heatmap {
  const skills = skillKeysIn(d, base);
  const cohorts = (Object.keys(d.cohorts) as CohortKey[]).filter((c) => base.some((e) => e.cohort === c));
  let max: number | null = null;
  let min: number | null = null;
  const cells = cohorts.map((c) =>
    skills.map((k) => {
      const s = skillStat(
        base.filter((e) => e.cohort === c),
        k,
      );
      if (!s.n || s.delta === null) return null;
      const delta = s.delta;
      max = max === null ? delta : Math.max(max, delta);
      if (delta > 0) min = min === null ? delta : Math.min(min, delta);
      return { delta, n: s.n };
    }),
  );
  return { cohorts, skills, cells, min, max };
}

/** Gold scale: lightest (smallest positive change) → #F5C36A → darkest (largest). Single value = midpoint. */
export function goldAt(k: number): string {
  const stops = [
    [253, 241, 214],
    [245, 195, 106],
    [227, 165, 63],
  ];
  const i = k < 0.5 ? 0 : 1;
  const f = k < 0.5 ? k * 2 : (k - 0.5) * 2;
  const a = stops[i];
  const b = stops[i + 1];
  return `rgb(${a.map((v, j) => Math.round(v + (b[j] - v) * f)).join(',')})`;
}

export const heatColor = (delta: number, min: number | null, max: number | null): string =>
  goldAt(min !== null && max !== null && max > min ? (delta - min) / (max - min) : 0.5);
