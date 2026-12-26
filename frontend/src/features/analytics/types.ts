import type { AssessmentDataset } from '../assessments/types';
import type { Filters, ScopedEnrolment } from './metrics';

/** Development-preview states. `insufficient` / `noresults` can also arise from real filters. */
export type AnalyticsSim = 'ready' | 'loading' | 'empty' | 'failure' | 'insufficient' | 'noresults';

export type AnalyticsView = 'overview' | 'programs' | 'cohorts' | 'skills' | 'trends';

/**
 * Proposed data seam (NOT a backend contract): the UI only sees a dataset. The synthetic implementation reuses the
 * Phase 06/07 fixtures so all three phases show the same people and numbers. A real source can be asynchronous;
 * Loading / error / empty are driven by the page's `sim` prop in this preview; a real source would map its own status to it.
 */
export interface AnalyticsDataSource {
  getDataset(): AssessmentDataset;
}

export interface AnalyticsViewProps {
  data: AssessmentDataset;
  /** Enrolments in scope: every active filter is already applied (single source for KPIs, charts and tables). */
  es: ScopedEnrolment[];
  filters: Filters;
  /** True when the preview forces the "insufficient" state. */
  forceInsufficient: boolean;
}
