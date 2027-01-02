import type { AssessmentDataset, CohortKey } from '../assessments/types';

/** Phase 09 types. All shapes are PROPOSED for the design; none is a backend or model contract. */
export type AiView = 'overview' | 'predictive' | 'nlp' | 'recs' | 'explain' | 'readiness';

/**
 * Development-preview states. Several are *model* states, not data states: they say a model capability is not
 * available, which is different from loading, an empty result or an error.
 */
export type AiSim =
  | 'ready'
  | 'loading'
  | 'empty'
  | 'error'
  | 'modelunavail'
  | 'insufficient'
  | 'awaitval'
  | 'explunavail'
  | 'noresults';

/** Status vocabulary (icon + outline + label, never colour alone). */
export type StatusKind = 'notconf' | 'awaitdata' | 'eval' | 'unavail' | 'preview';

export type InsightType = 'pred' | 'nlp' | 'rec';
export type ReviewStatus = 'needs' | 'reviewed' | 'deferred' | 'dismissed';
export type ThemeKey = 'pace' | 'examples' | 'materials' | 'facilitator' | 'logistics' | 'assessment';
export type RecKind = 'skill' | 'await' | 'theme' | 'none';
export type ComponentKey = 'pred' | 'nlp' | 'expl' | 'recs' | 'adapt';
export type TextLang = 'ar' | 'en';

/** Which capability a gate applies to. */
export type GateTarget = 'pred' | 'nlp' | 'explain' | 'recs';
export type GateKey = 'g_mu' | 'g_ins' | 'g_av' | 'g_eu';

/** An illustrative insight example. It is never produced by a model. */
export interface Insight {
  id: string;
  ty: InsightType;
  c: CohortKey;
  th?: ThemeKey;
  k?: RecKind;
  /** Initial review state of the example. */
  rs: ReviewStatus;
}

/** An invented, anonymised feedback text. No participant is identified. */
export interface FeedbackExample {
  id: string;
  c: CohortKey;
  th: ThemeKey;
  lg: TextLang;
  tx: string;
}

export interface AiFilters {
  prog: string;
  coh: string;
  ty: InsightType | 'all';
  rs: ReviewStatus | 'all';
  q: string;
  lang: TextLang | 'all';
}

export const NO_AI_FILTERS: AiFilters = { prog: 'all', coh: 'all', ty: 'all', rs: 'all', q: '', lang: 'all' };

/** Props shared by the six views. `sim` is the development-preview state; real filters live in the URL. */
export interface AiViewProps {
  data: AssessmentDataset;
  sim: AiSim;
  filters: AiFilters;
  selection: { pc: string; xc: string; xf: string; th: string; open: string };
  /** Current query string, kept when navigating between views and when picking an insight. */
  search: string;
  onFilter: (patch: Partial<AiFilters>) => void;
  onSelect: (patch: Partial<AiViewProps['selection']>) => void;
  onReset: () => void;
  /** Back to the illustrative preview state. */
  onBack: () => void;
}
