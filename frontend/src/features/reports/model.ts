import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';
import { REPORT_TYPES, TYPE_BY_ID, allowedSections, sectionDef } from './catalog';
import {
  DEFAULT_REFERENCE,
  MIN_PAIRS,
  NO_FILTERS,
  aggregate,
  scope,
  type Aggregate,
  type Filters,
  type ScopedEnrolment,
} from './shared';
import type {
  ConfigIssue,
  GapBasis,
  Lang,
  ReportConfig,
  ReportTypeId,
  SampleEntry,
  SectionId,
} from './types';

/* ---------- configuration ---------- */

/** Default program for report types that need a specific one (design default). */
const DEFAULT_PROGRAM = 'PRG-02';

export const defaultConfig = (language: Lang): ReportConfig => ({
  type: 'training',
  programId: DEFAULT_PROGRAM,
  cohort: 'all',
  period: { preset: 'all', from: '', to: '' },
  language,
  title: null,
  participantDetail: 'aggregate',
  selection: {},
  gapBasis: 'post',
  gapReference: DEFAULT_REFERENCE,
});

/** Switching type keeps the scope valid: a type that needs a program gets one, the portfolio type has none. */
export function setType(c: ReportConfig, type: ReportTypeId): ReportConfig {
  const def = TYPE_BY_ID[type];
  let { programId, cohort } = c;
  if (type === 'institution') {
    programId = 'all';
    cohort = 'all';
  } else if (def.needsProgram && programId === 'all') {
    programId = DEFAULT_PROGRAM;
    cohort = 'all';
  }
  return { ...c, type, programId, cohort };
}

/** A cohort belongs to one program: changing the program drops a cohort that does not exist there. */
export function setProgram(data: AssessmentDataset, c: ReportConfig, programId: string): ReportConfig {
  const keep = c.cohort !== 'all' && data.cohorts[c.cohort as CohortKey]?.programId === programId;
  return { ...c, programId, cohort: keep ? c.cohort : 'all' };
}

/** Cohorts offered for a program (all cohorts of the dataset when "all programs"). */
export function cohortsFor(data: AssessmentDataset, programId: string): CohortKey[] {
  return (Object.keys(data.cohorts) as CohortKey[]).filter(
    (k) => programId === 'all' || data.cohorts[k].programId === programId,
  );
}

/** Selected sections of a type, in catalog order, with the required ones always included. */
export function selectedSections(c: ReportConfig, type: ReportTypeId = c.type): SectionId[] {
  const def = TYPE_BY_ID[type];
  if (def.unavailable) return [];
  const chosen = new Set<SectionId>(c.selection[type] ?? def.sections);
  return allowedSections(type)
    .filter((s) => s.required || chosen.has(s.id))
    .map((s) => s.id);
}

export function toggleSection(c: ReportConfig, id: SectionId, on: boolean): ReportConfig {
  if (sectionDef(id).required) return c;
  const cur = new Set(selectedSections(c));
  if (on) cur.add(id);
  else cur.delete(id);
  return { ...c, selection: { ...c.selection, [c.type]: [...cur] } };
}

export const resetSections = (c: ReportConfig, type: ReportTypeId = c.type): ReportConfig => {
  const { [type]: _dropped, ...rest } = c.selection;
  void _dropped;
  return { ...c, selection: rest };
};

export function validate(data: AssessmentDataset, c: ReportConfig): ConfigIssue[] {
  const out: ConfigIssue[] = [];
  const def = TYPE_BY_ID[c.type];
  // An unavailable type is the single problem: nothing else about its configuration matters.
  if (def.unavailable) return [{ field: 'type', code: 'type_unavailable' }];
  if (c.programId !== 'all' && !data.programs.some((p) => p.id === c.programId))
    out.push({ field: 'program', code: 'program_unknown' });
  else if (def.needsProgram && c.programId === 'all')
    out.push({ field: 'program', code: 'program_required' });
  if (c.cohort !== 'all') {
    const k = data.cohorts[c.cohort as CohortKey];
    if (!k || (c.programId !== 'all' && k.programId !== c.programId))
      out.push({ field: 'cohort', code: 'cohort_mismatch' });
  }
  if (c.period.preset === 'custom') {
    if (!c.period.from || !c.period.to) out.push({ field: 'period', code: 'dates_required' });
    else if (c.period.from > c.period.to) out.push({ field: 'period', code: 'dates_order' });
  }
  if (c.title !== null && c.title.trim() === '') out.push({ field: 'title', code: 'title_empty' });
  if (selectedSections(c).length === 0) out.push({ field: 'sections', code: 'no_sections' });
  return out;
}

/* ---------- scope and metrics (shared with Advanced Analytics) ---------- */

export function filtersOf(c: ReportConfig): Filters {
  return {
    ...NO_FILTERS,
    datePreset: c.period.preset,
    dateFrom: c.period.from,
    dateTo: c.period.to,
    programId: c.programId === 'all' ? '' : c.programId,
    cohort: c.cohort === 'all' ? '' : c.cohort,
  };
}

export const scopedEnrolments = (data: AssessmentDataset, c: ReportConfig): ScopedEnrolment[] =>
  scope(data, filtersOf(c));

export interface Summary {
  enrolments: number;
  unique: number;
  programs: number;
  agg: Aggregate;
}

/** Enrolments and unique participants are different counts: a participant in two programs counts twice in the first. */
export function summarise(_data: AssessmentDataset, es: readonly ScopedEnrolment[]): Summary {
  return {
    enrolments: es.length,
    unique: new Set(es.map((e) => e.ref)).size,
    programs: new Set(es.map((e) => e.programId)).size,
    agg: aggregate(es),
  };
}

/** Paired change is not reported below the (illustrative) minimum, or when a state simulates the condition. */
export const isInsufficient = (agg: Aggregate, forced = false): boolean => forced || agg.pairs < MIN_PAIRS;

export interface Coverage {
  /** Skill slots in scope (enrolment × skill). */
  slots: number;
  /** Slots with at least one score. A missing score is never counted as zero. */
  scored: number;
}

export function coverageOf(es: readonly ScopedEnrolment[]): Coverage {
  let slots = 0;
  let scored = 0;
  for (const e of es)
    for (const s of e.skills) {
      slots++;
      if (s.pre !== null || s.post !== null) scored++;
    }
  return { slots, scored };
}

/** Three exclusive groups that add up to the enrolments in scope. */
export function coverageSegments(agg: Aggregate) {
  return { pair: agg.pairs, preOnly: agg.withPre - agg.pairs, none: agg.n - agg.withPre };
}

export const BANDS = [
  { id: '0-24', lo: 0, hi: 24 },
  { id: '25-49', lo: 25, hi: 49 },
  { id: '50-74', lo: 50, hi: 74 },
  { id: '75-99', lo: 75, hi: 99 },
  { id: '100', lo: 100, hi: 100 },
] as const;

/** Progress bands are illustrative. Each enrolment falls in exactly one band. */
export function progressBands(es: readonly ScopedEnrolment[]) {
  return BANDS.map((b) => ({
    id: b.id,
    count: es.filter((e) => e.progress >= b.lo && (b.id === '100' || e.progress < b.hi + 1)).length,
  }));
}

export type WarningCode =
  'no_enrolments' | 'not_started' | 'no_pre' | 'no_post' | 'low_pairs' | 'skills_unscored';
export interface Warning {
  code: WarningCode;
  values: Record<string, number>;
}

export function warningsFor(
  data: AssessmentDataset,
  c: ReportConfig,
  cov: Coverage,
  agg: Aggregate,
): Warning[] {
  if (agg.n === 0) return [{ code: 'no_enrolments', values: {} }];
  const w: Warning[] = [];
  const prog = data.programs.find((p) => p.id === c.programId);
  if (prog?.status === 'up' && agg.withPre === 0) w.push({ code: 'not_started', values: {} });
  else if (agg.n - agg.withPre > 0) w.push({ code: 'no_pre', values: { n: agg.n - agg.withPre } });
  if (agg.n - agg.withPost > 0 && !(prog?.status === 'up' && agg.withPre === 0))
    w.push({ code: 'no_post', values: { n: agg.n - agg.withPost } });
  if (agg.pairs < MIN_PAIRS && !(prog?.status === 'up' && agg.withPre === 0))
    w.push({ code: 'low_pairs', values: { n: agg.pairs } });
  if (cov.slots - cov.scored > 0) w.push({ code: 'skills_unscored', values: { n: cov.slots - cov.scored } });
  return w;
}

/* ---------- skills ---------- */

export function skillKeys(es: readonly ScopedEnrolment[]): SkillKey[] {
  const seen = new Set<SkillKey>();
  for (const e of es) for (const s of e.skills) seen.add(s.k);
  return [...seen];
}

const mean = (xs: number[]): number | null => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

export interface SkillRow {
  skill: SkillKey;
  /** Paired means: only slots with both scores. */
  preP: number | null;
  postP: number | null;
  change: number | null;
  pairs: number;
  /** Independent means (not paired). */
  preAll: number | null;
  postAll: number | null;
  nPre: number;
  nPost: number;
}

export function skillRows(es: readonly ScopedEnrolment[]): SkillRow[] {
  return skillKeys(es).map((skill) => {
    const slots = es.flatMap((e) => e.skills.filter((s) => s.k === skill));
    const both = slots.filter((s) => s.pre !== null && s.post !== null);
    const pre = slots.filter((s) => s.pre !== null).map((s) => s.pre as number);
    const post = slots.filter((s) => s.post !== null).map((s) => s.post as number);
    return {
      skill,
      preP: mean(both.map((s) => s.pre as number)),
      postP: mean(both.map((s) => s.post as number)),
      change: mean(both.map((s) => (s.post as number) - (s.pre as number))),
      pairs: both.length,
      preAll: mean(pre),
      postAll: mean(post),
      nPre: pre.length,
      nPost: post.length,
    };
  });
}

export interface GapRow {
  skill: SkillKey;
  level: number | null;
  n: number;
  reference: number;
  /** reference − level. Null when no score exists (never 0). */
  gap: number | null;
}

/** Largest gap first. Skills without a score come last and carry no gap. Not a ranking of people. */
export function gapRows(es: readonly ScopedEnrolment[], basis: GapBasis, reference: number): GapRow[] {
  const rows = skillKeys(es).map((skill): GapRow => {
    const vals = es
      .flatMap((e) => e.skills.filter((s) => s.k === skill).map((s) => s[basis]))
      .filter((v): v is number => v !== null);
    const level = mean(vals);
    return { skill, level, n: vals.length, reference, gap: level === null ? null : reference - level };
  });
  return rows.sort((a, b) => (a.gap === null ? 1 : b.gap === null ? -1 : b.gap - a.gap));
}

export interface EvidenceRow {
  skill: SkillKey;
  complete: number;
  partial: number;
  none: number;
}

/** Each enrolment × skill slot counts once: complete pair, one assessment only, or nothing recorded. */
export function evidenceRows(es: readonly ScopedEnrolment[]): EvidenceRow[] {
  return skillKeys(es).map((skill) => {
    const slots = es.flatMap((e) => e.skills.filter((s) => s.k === skill));
    const complete = slots.filter((s) => s.pre !== null && s.post !== null).length;
    const partial = slots.filter((s) => (s.pre !== null) !== (s.post !== null)).length;
    return { skill, complete, partial, none: slots.length - complete - partial };
  });
}

/** Participants with at least one skill that has complete paired evidence. */
export function passportSummary(es: readonly ScopedEnrolment[]) {
  const refs = new Set(es.map((e) => e.ref));
  const withPaired = new Set(
    es.filter((e) => e.skills.some((s) => s.pre !== null && s.post !== null)).map((e) => e.ref),
  );
  return { withPaired: withPaired.size, participants: refs.size };
}

export interface ParticipantRow {
  /** Pseudonymous reference only (P-1002). No names exist in the dataset or are shown. */
  ref: string;
  enrolments: ScopedEnrolment[];
}

export function participantRows(es: readonly ScopedEnrolment[]): ParticipantRow[] {
  const by = new Map<string, ScopedEnrolment[]>();
  for (const e of es) by.set(e.ref, [...(by.get(e.ref) ?? []), e]);
  return [...by.keys()].sort().map((ref) => ({ ref, enrolments: by.get(ref)! }));
}

/* ---------- overview samples ---------- */

const PERIOD: Record<SampleEntry['period'], ReportConfig['period']['preset']> = {
  all: 'all',
  h1: 'h1',
  h2: 'h2',
};

export function sampleConfig(s: SampleEntry, lang: Lang): ReportConfig {
  return {
    ...defaultConfig(lang),
    type: s.type,
    programId: s.programId,
    cohort: s.cohort,
    period: { preset: PERIOD[s.period], from: '', to: '' },
  };
}

export function sampleCoverage(data: AssessmentDataset, s: SampleEntry) {
  const agg = aggregate(scopedEnrolments(data, sampleConfig(s, 'en')));
  return { n: agg.n, pairs: agg.pairs, pct: agg.pairedCoverage };
}

export interface SampleFilters {
  q: string;
  type: 'all' | ReportTypeId;
  programId: string;
  cohort: string;
  period: 'all' | 'h1' | 'h2';
  status: 'all' | SampleEntry['status'];
}

/** Overview filters come from the URL, so every value is checked; unknown values fall back to "all". */
export function sanitizeFilters(
  data: AssessmentDataset,
  raw: { q: string; type: string; programId: string; cohort: string; period: string; status: string },
): { filters: SampleFilters; invalid: (keyof typeof raw)[] } {
  const invalid: (keyof typeof raw)[] = [];
  const pick = <T extends string>(key: keyof typeof raw, ok: readonly string[]): T | 'all' => {
    const v = raw[key];
    if (v === 'all' || ok.includes(v)) return v as T | 'all';
    invalid.push(key);
    return 'all';
  };
  const filters: SampleFilters = {
    q: raw.q.slice(0, 80),
    type: pick<ReportTypeId>(
      'type',
      REPORT_TYPES.map((r) => r.id),
    ),
    programId: pick(
      'programId',
      data.programs.map((p) => p.id),
    ),
    cohort: pick('cohort', Object.keys(data.cohorts)),
    period: pick<'h1' | 'h2'>('period', ['h1', 'h2']),
    status: pick<SampleEntry['status']>('status', ['dr', 'rv', 'pt', 'ua']),
  };
  return { filters, invalid };
}

export function filterSamples(
  data: AssessmentDataset,
  samples: SampleEntry[],
  f: SampleFilters,
  label: (s: SampleEntry) => string = (s) => s.id,
): SampleEntry[] {
  const q = f.q.trim().toLowerCase();
  return samples.filter((s) => {
    if (f.type !== 'all' && s.type !== f.type) return false;
    if (f.programId !== 'all' && s.programId !== f.programId) return false;
    if (f.cohort !== 'all' && s.cohort !== f.cohort) return false;
    if (f.period !== 'all' && s.period !== f.period) return false;
    if (f.status !== 'all' && s.status !== f.status) return false;
    if (!q) return true;
    const prog = data.programs.find((p) => p.id === s.programId);
    return [s.id, label(s), prog?.en, prog?.ar].some((x) => (x ?? '').toLowerCase().includes(q));
  });
}

/* ---------- A4 pagination (pure: heights are measured in the browser and injected) ---------- */

/**
 * Packs blocks (by measured height) into pages. `first` / `rest` are the header heights of the first and later pages,
 * `capacity` the usable page height, `gap` the space between blocks. A block taller than a page sits alone; no block is
 * ever dropped. Unknown (zero) heights all fit on one page.
 */
export function packBlocks(
  heights: number[],
  o: { first: number; rest: number; capacity: number; gap: number },
): number[][] {
  const pages: number[][] = [];
  let cur: number[] = [];
  let used = o.first;
  heights.forEach((h, i) => {
    const need = h + (cur.length ? o.gap : 0);
    if (cur.length && used + need > o.capacity) {
      pages.push(cur);
      cur = [];
      used = o.rest;
    }
    used += h + (cur.length ? o.gap : 0);
    cur.push(i);
  });
  if (cur.length) pages.push(cur);
  return pages;
}

export { REPORT_TYPES };
