import type { DatePreset } from './shared';

/** Proposed vocabulary, not a backend contract. 'ai' is a category whose outputs do not exist yet. */
export type ReportTypeId = 'training' | 'cohort' | 'compare' | 'skillgap' | 'progress' | 'institution' | 'ai';
export type SectionId =
  | 'summary'
  | 'program'
  | 'enrol'
  | 'progress'
  | 'coverage'
  | 'paired'
  | 'cohorts'
  | 'skills'
  | 'gaps'
  | 'evidence'
  | 'partprog'
  | 'passport'
  | 'portfolio'
  | 'insights'
  | 'limits'
  | 'sources';
export type Lang = 'ar' | 'en';
export type ParticipantDetail = 'aggregate' | 'pseudonymous' | 'named_restricted';
export type ReportView = 'overview' | 'config' | 'training' | 'skills' | 'institution' | 'document';
export type GapBasis = 'pre' | 'post';

/** Development-preview states. `insufficient`, `partial` and `noresults` can also arise from real scopes. */
export type ReportsSim =
  'ready' | 'loading' | 'empty' | 'error' | 'noresults' | 'insufficient' | 'partial' | 'restricted';

export interface ReportConfig {
  type: ReportTypeId;
  /** A program id or 'all'. */
  programId: string;
  /** A cohort key or 'all'. */
  cohort: string;
  period: { preset: DatePreset; from: string; to: string };
  /** Independent of the interface language. */
  language: Lang;
  /** null = the generated default title. An empty string is invalid. */
  title: string | null;
  participantDetail: ParticipantDetail;
  /** Selected sections remembered per type. */
  selection: Partial<Record<ReportTypeId, SectionId[]>>;
  gapBasis: GapBasis;
  /** Illustrative reference level for the gap view (0–100). Not an institutional policy. */
  gapReference: number;
}

export type IssueField = 'type' | 'program' | 'cohort' | 'period' | 'title' | 'sections';
export type IssueCode =
  | 'type_unavailable'
  | 'program_required'
  | 'program_unknown'
  | 'cohort_mismatch'
  | 'dates_required'
  | 'dates_order'
  | 'title_empty'
  | 'no_sections';
export interface ConfigIssue {
  field: IssueField;
  code: IssueCode;
}

export type SampleStatus = 'dr' | 'rv' | 'pt' | 'ua';
/** Illustrative sample entry. It is NOT a generated document. */
export interface SampleEntry {
  id: string;
  type: ReportTypeId;
  programId: string;
  cohort: string;
  period: 'all' | 'h1' | 'h2';
  status: SampleStatus;
}
