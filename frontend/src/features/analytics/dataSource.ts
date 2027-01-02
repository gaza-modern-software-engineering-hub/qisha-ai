import { syntheticAdapter } from '../assessments/adapter';
import type { AnalyticsDataSource } from './types';

/** Development-only source: the shared synthetic fixtures (same data as Phases 06 and 07). */
export const syntheticAnalyticsSource: AnalyticsDataSource = {
  getDataset: () => syntheticAdapter.getDataset(),
};
