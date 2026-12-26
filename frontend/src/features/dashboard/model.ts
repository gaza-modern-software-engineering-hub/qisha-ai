import type {
  CohortPoint,
  DashboardDataset,
  DashboardFilters,
  DashboardModel,
  ProgramKey,
  ProgramProgress,
  SkillKey,
  SkillRow,
} from './types';

/** Median; for an even count the mean of the two middle values, rounded half up. */
export function median(values: number[]): number {
  const s = [...values].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : Math.round((s[m - 1] + s[m]) / 2);
}

function cohortPoints(data: DashboardDataset, { period, program }: DashboardFilters): CohortPoint[] {
  const shown = data.periods[period].cohortsShown;
  const start = data.cohorts.length - shown;
  return data.cohorts.slice(start).map((cohort, k) => {
    const i = start + k;
    const mean = (src: Record<ProgramKey, number[]>) =>
      Math.round(data.programs.reduce((sum, p) => sum + src[p][i], 0) / data.programs.length);
    const pre = program === 'all' ? mean(data.preMedian) : data.preMedian[program][i];
    const post = program === 'all' ? mean(data.postMedian) : data.postMedian[program][i];
    return { cohort, pre, post, change: post - pre };
  });
}

function progressRows(data: DashboardDataset, { period, program }: DashboardFilters): ProgramProgress[] {
  const scale = data.periods[period].scale;
  return data.programs.map((p) => {
    const [c, i, n] = data.progressCounts12m[p].map((x) => Math.max(0, Math.round(x * scale)));
    const completed = period !== '12m' && c === 0 ? 1 : c; // never show a program with zero completed outside 12m
    const total = completed + i + n;
    return {
      program: p,
      completed,
      inProgress: i,
      notStarted: n,
      total,
      completedPct: Math.round((completed / total) * 100),
      selected: program === 'all' || program === p,
    };
  });
}

function skillRows(data: DashboardDataset, { program }: DashboardFilters): SkillRow[] {
  const ref = data.referenceLevel;
  return (Object.keys(data.skills12m) as SkillKey[])
    .map((skill) => {
      const value = Math.max(0, Math.min(100, data.skills12m[skill] + data.skillProgramOffset[program]));
      // Correction to the handoff rule: a skill at or above the reference has a gap of 0, never negative.
      return { skill, value, gap: Math.max(0, ref - value) };
    })
    .sort((a, b) => b.gap - a.gap || b.value - a.value);
}

/** Derives everything the Dashboard shows from one dataset and the current filters. Pure. */
export function buildDashboardModel(data: DashboardDataset, filters: DashboardFilters): DashboardModel {
  const progress = progressRows(data, filters);
  const selected = progress.filter((p) => p.selected);
  const participants = selected.reduce((s, p) => s + p.total, 0);
  const completed = selected.reduce((s, p) => s + p.completed, 0);
  const cohorts = cohortPoints(data, filters);
  const paired = Math.round(participants * data.pairedRatio);
  return {
    kpis: {
      participants,
      paired,
      unpaired: participants - paired,
      medianChange: median(cohorts.map((c) => c.change)),
      completionRate: participants ? Math.round((completed / participants) * 100) : 0,
    },
    completionTotals: {
      completed,
      inProgress: selected.reduce((s, p) => s + p.inProgress, 0),
      notStarted: selected.reduce((s, p) => s + p.notStarted, 0),
    },
    cohorts,
    progress,
    skills: skillRows(data, filters),
    referenceLevel: data.referenceLevel,
    activityIds: data.activities.slice(0, data.periods[filters.period].activityVisible),
  };
}
