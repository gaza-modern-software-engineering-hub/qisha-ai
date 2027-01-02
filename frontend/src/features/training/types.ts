/** Phase 06 types. All shapes are PROPOSED for the design; none is a backend contract. */
export type ProgramStatus = 'active' | 'up' | 'done' | 'draft';
export type SimState = 'ready' | 'loading' | 'empty' | 'failure';
export type CohortId = 'A' | 'B' | 'C' | 'D' | 'E' | 'F' | 'G';
export type SkillId = 'communication' | 'planning' | 'collab' | 'data' | 'problem' | 'empathy';
export type StatusFilter = 'all' | ProgramStatus;
export type ProgramMode = 'cards' | 'table';
export type ProgramTab = 'ov' | 'as' | 'pa' | 'ac';

export interface Program {
  id: string;
  en: string;
  ar: string;
  st: ProgramStatus;
  s: string | null;
  e: string | null;
  ic: string;
  /** Art-band gradient stop, a design detail of the handoff. */
  gx: string;
  de: string;
  da: string;
  sk: SkillId[];
}

export interface SkillScore {
  k: SkillId;
  pre: number | null;
  post: number | null;
}

export interface Enrollment {
  pid: string;
  num: number;
  prog: string;
  coh: CohortId;
  progress: number;
  pre: number | null;
  post: number | null;
  preD: string | null;
  postD: string | null;
  sk: SkillScore[];
}

export interface TrainingDataset {
  programs: Program[];
  skills: Record<SkillId, [string, string]>;
  cohorts: Record<CohortId, [string, string]>;
  cohortToProgram: Record<CohortId, string>;
  enrollments: Enrollment[];
}

export interface ProgramStats {
  es: Enrollment[];
  n: number;
  co: CohortId[];
  prog: number;
  pre: number | null;
  post: number | null;
  withPre: number;
  withPost: number;
}

export interface ActivityEvent {
  d: string;
  t: 'pre' | 'post';
  e: Enrollment;
}

export interface ParticipantFilters {
  q: string;
  prog: string;
  coh: string;
}
