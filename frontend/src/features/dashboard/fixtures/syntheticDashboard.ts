import type { DashboardDataset } from '../types';

/**
 * SYNTHETIC SAMPLE DATA for design review only. Not real results, not an API contract.
 * Invented for the approved Dashboard design; replace with the confirmed data layer when it exists.
 */
export const syntheticDashboard: DashboardDataset = {
  programs: ['p1', 'p2', 'p3'],
  cohorts: ['A', 'B', 'C', 'D', 'E', 'F'],
  periods: {
    '30d': { scale: 0.35, cohortsShown: 2, activityVisible: 3 },
    '90d': { scale: 0.7, cohortsShown: 4, activityVisible: 4 },
    '12m': { scale: 1, cohortsShown: 6, activityVisible: 5 },
  },
  preMedian: {
    p1: [44, 47, 40, 49, 43, 46],
    p2: [40, 43, 36, 45, 39, 42],
    p3: [41, 44, 37, 46, 40, 43],
  },
  postMedian: {
    p1: [70, 74, 63, 72, 69, 73],
    p2: [63, 66, 58, 66, 62, 65],
    p3: [62, 67, 57, 65, 63, 66],
  },
  progressCounts12m: { p1: [49, 4, 1], p2: [36, 5, 1], p3: [25, 5, 2] },
  skills12m: { s1: 64, s2: 72, s3: 58, s4: 67, s5: 78, s6: 55 },
  skillProgramOffset: { all: 0, p1: 3, p2: -2, p3: -4 },
  referenceLevel: 80,
  pairedRatio: 0.875,
  activities: [
    { id: 'a1', icon: 'import' },
    { id: 'a2', icon: 'assessments' },
    { id: 'a3', icon: 'programs' },
    { id: 'a4', icon: 'participants' },
    { id: 'a5', icon: 'reports' },
  ],
};
