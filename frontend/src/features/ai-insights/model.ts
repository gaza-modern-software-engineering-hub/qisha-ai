import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';
import { MIN_PAIRS, avg } from '../analytics/metrics';
import type { AiFilters, Insight, InsightType, ReviewStatus } from './types';

/**
 * Descriptive facts about the shared synthetic dataset (the same people and numbers as Phases 06 to 08). Nothing here
 * is a model output. Coverage is descriptive and is never presented as model readiness.
 */
export interface CohortStat {
  n: number;
  pre: number;
  pair: number;
  /** Pre-assessment recorded, post-assessment still awaited. */
  only: number;
}

export const cohortKeys = (data: AssessmentDataset): CohortKey[] => Object.keys(data.cohorts) as CohortKey[];

export function cohortStat(data: AssessmentDataset, c: CohortKey): CohortStat {
  const es = data.enrolments.filter((e) => e.cohort === c);
  return {
    n: es.length,
    pre: es.filter((e) => e.pre !== null).length,
    pair: es.filter((e) => e.pre !== null && e.post !== null).length,
    only: es.filter((e) => e.pre !== null && e.post === null).length,
  };
}

/** Illustrative sufficiency rule (same design value as Phase 08): at least MIN_PAIRS complete pairs. */
export const hasEnoughRecords = (data: AssessmentDataset, c: CohortKey): boolean =>
  cohortStat(data, c).pair >= MIN_PAIRS;

/** Skill with the lowest average level in a cohort (latest score per skill: post, else pre). Missing is never 0. */
export function lowestSkill(
  data: AssessmentDataset,
  c: CohortKey,
): { k: SkillKey; v: number; n: number } | null {
  const es = data.enrolments.filter((e) => e.cohort === c);
  let best: { k: SkillKey; v: number; n: number } | null = null;
  (Object.keys(data.skills) as SkillKey[]).forEach((k) => {
    const vals: number[] = [];
    es.forEach((e) =>
      e.skills.forEach((s) => {
        if (s.k !== k) return;
        const x = s.post !== null ? s.post : s.pre;
        if (x !== null) vals.push(x);
      }),
    );
    if (!vals.length) return;
    const a = avg(vals);
    if (a !== null && (!best || a < best.v)) best = { k, v: a, n: vals.length };
  });
  return best;
}

/** Descriptive coverage across the dataset: complete pairs over enrolments (not model readiness). */
export function dataReadiness(data: AssessmentDataset): { a: number; b: number; p: number } {
  let a = 0;
  let b = 0;
  cohortKeys(data).forEach((c) => {
    const s = cohortStat(data, c);
    a += s.pair;
    b += s.n;
  });
  return { a, b, p: b ? Math.round((a / b) * 100) : 0 };
}

export function cohortsInScope(data: AssessmentDataset, f: Pick<AiFilters, 'prog' | 'coh'>): CohortKey[] {
  return cohortKeys(data).filter(
    (c) => (f.prog === 'all' || data.cohorts[c].programId === f.prog) && (f.coh === 'all' || c === f.coh),
  );
}

export const hasAiFilters = (f: AiFilters): boolean =>
  f.prog !== 'all' || f.coh !== 'all' || f.ty !== 'all' || f.rs !== 'all' || f.q !== '' || f.lang !== 'all';

/** Insights in scope: cohort scope, type, review status and a free-text search over title, context, id and type. */
export function filterInsights(
  all: readonly Insight[],
  scope: readonly CohortKey[],
  f: AiFilters,
  status: (i: Insight) => ReviewStatus,
  haystack: (i: Insight) => string,
): Insight[] {
  const q = f.q.trim().toLowerCase();
  return all.filter((i) => {
    if (!scope.includes(i.c)) return false;
    if (f.ty !== 'all' && i.ty !== f.ty) return false;
    if (f.rs !== 'all' && status(i) !== f.rs) return false;
    return !q || haystack(i).toLowerCase().includes(q);
  });
}

/** Round-robin by type (prediction, text, recommendation) so the overview shows a mix. */
export function interleave(list: readonly Insight[]): Insight[] {
  const by: Record<InsightType, Insight[]> = { pred: [], nlp: [], rec: [] };
  list.forEach((i) => by[i.ty].push(i));
  const out: Insight[] = [];
  for (let j = 0; out.length < list.length; j++)
    (['pred', 'nlp', 'rec'] as const).forEach((k) => {
      const x = by[k][j];
      if (x) out.push(x);
    });
  return out;
}
