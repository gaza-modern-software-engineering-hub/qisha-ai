/** Phase 07 types. All shapes are PROPOSED for the design; none is a backend contract. */
export type SimState = 'ready' | 'loading' | 'empty' | 'failure';
export type AssessmentType = 'pre' | 'post';
/** Proposed vocabulary: Completed = has a score, Awaiting = post not yet recorded, Scheduled = pre not taken. */
export type AssessmentStatus = 'done' | 'wait' | 'sched';
export type SkillKey = 'communication' | 'planning' | 'collab' | 'data' | 'problem' | 'empathy';
export type CohortKey = 'A' | 'B' | 'C' | 'D' | 'E' | 'F' | 'G';
export type TypeFilter = 'all' | AssessmentType;
export type StatusFilter = 'all' | AssessmentStatus;

export interface AssessmentProgram {
  id: string;
  en: string;
  ar: string;
  status: 'active' | 'up' | 'done' | 'draft';
  start: string | null;
  end: string | null;
  skills: SkillKey[];
}

export interface EnrolmentSkill {
  k: SkillKey;
  pre: number | null;
  post: number | null;
}

/** One participant in one program. A missing score or date is null, never 0. */
export interface Enrolment {
  participantRef: string;
  programId: string;
  cohort: CohortKey;
  progress: number;
  pre: number | null;
  preDate: string | null;
  post: number | null;
  postDate: string | null;
  skills: EnrolmentSkill[];
}

export interface AssessmentRecord {
  id: string;
  participantRef: string;
  programId: string;
  cohort: CohortKey;
  type: AssessmentType;
  score: number | null;
  date: string | null;
  status: AssessmentStatus;
  skills: { key: SkillKey; score: number | null }[];
}

export interface AssessmentDataset {
  programs: AssessmentProgram[];
  skills: Record<SkillKey, [string, string]>;
  cohorts: Record<CohortKey, { names: [string, string]; programId: string }>;
  enrolments: Enrolment[];
  records: AssessmentRecord[];
}

/**
 * Typed data-access boundary. Views receive an AssessmentDataset; the synthetic adapter can be replaced by a
 * real one when the backend contract is approved, without touching components.
 */
export interface AssessmentsAdapter {
  getDataset(): AssessmentDataset;
}

export interface RecordFilters {
  q: string;
  type: TypeFilter;
  status: StatusFilter;
  prog: string;
  coh: string;
}
