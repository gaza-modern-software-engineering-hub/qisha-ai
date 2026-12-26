/**
 * Frontend view-model types for the Dashboard.
 * These describe what the UI renders; they are NOT an API contract and carry no backend semantics.
 */
export type PeriodKey = '30d' | '90d' | '12m';
export type ProgramKey = 'p1' | 'p2' | 'p3';
export type ProgramFilter = 'all' | ProgramKey;
export type SkillKey = 's1' | 's2' | 's3' | 's4' | 's5' | 's6';
export type ActivityIcon = 'import' | 'assessments' | 'programs' | 'participants' | 'reports';
export type DashboardStatus = 'ready' | 'loading' | 'empty';

export interface DashboardFilters {
  period: PeriodKey;
  program: ProgramFilter;
}

export const DEFAULT_FILTERS: DashboardFilters = { period: '12m', program: 'all' };

/** Input dataset shape (numbers and keys only; all wording lives in the locale files). */
export interface DashboardDataset {
  programs: ProgramKey[];
  cohorts: string[];
  periods: Record<PeriodKey, { scale: number; cohortsShown: number; activityVisible: number }>;
  preMedian: Record<ProgramKey, number[]>;
  postMedian: Record<ProgramKey, number[]>;
  /** [completed, inProgress, notStarted] over 12 months. */
  progressCounts12m: Record<ProgramKey, [number, number, number]>;
  skills12m: Record<SkillKey, number>;
  skillProgramOffset: Record<ProgramFilter, number>;
  referenceLevel: number;
  pairedRatio: number;
  activities: { id: string; icon: ActivityIcon }[];
}

export interface CohortPoint {
  cohort: string;
  pre: number;
  post: number;
  change: number;
}

export interface ProgramProgress {
  program: ProgramKey;
  completed: number;
  inProgress: number;
  notStarted: number;
  total: number;
  completedPct: number;
  selected: boolean;
}

export interface SkillRow {
  skill: SkillKey;
  value: number;
  gap: number;
}

export interface DashboardModel {
  kpis: {
    participants: number;
    paired: number;
    unpaired: number;
    medianChange: number;
    completionRate: number;
  };
  completionTotals: { completed: number; inProgress: number; notStarted: number };
  cohorts: CohortPoint[];
  progress: ProgramProgress[];
  skills: SkillRow[];
  referenceLevel: number;
  activityIds: { id: string; icon: ActivityIcon }[];
}
