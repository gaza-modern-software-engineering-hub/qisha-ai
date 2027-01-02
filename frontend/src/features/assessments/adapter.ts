import { syntheticAssessments } from './fixtures/syntheticAssessments';
import type { AssessmentsAdapter } from './types';

/** Development-only adapter backed by synthetic fixtures. Replace when a real data source is approved. */
export const syntheticAdapter: AssessmentsAdapter = {
  getDataset: () => syntheticAssessments,
};
