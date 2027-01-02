import type { AnalyticsView } from './types';

/** Development preview base. Production routes (proposal: /analytics/*) are not registered in this phase. */
export const ANALYTICS_PREVIEW_BASE = '/dev/analytics-preview';

export const analyticsPaths: Record<AnalyticsView, string> = {
  overview: ANALYTICS_PREVIEW_BASE,
  programs: `${ANALYTICS_PREVIEW_BASE}/programs`,
  cohorts: `${ANALYTICS_PREVIEW_BASE}/cohorts`,
  skills: `${ANALYTICS_PREVIEW_BASE}/skills`,
  trends: `${ANALYTICS_PREVIEW_BASE}/trends`,
};

export const VIEWS: AnalyticsView[] = ['overview', 'programs', 'cohorts', 'skills', 'trends'];

export function viewFromPath(pathname: string): AnalyticsView {
  const last = pathname.replace(/\/+$/, '').split('/').pop() as AnalyticsView;
  return VIEWS.includes(last) && last !== 'overview' ? last : 'overview';
}
