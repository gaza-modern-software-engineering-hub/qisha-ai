import type { ReportView } from './types';

/** Development-preview routes. The module has no production route yet. */
export const RP_BASE = '/dev/reports-preview';

const SEG: Record<ReportView, string> = {
  overview: '',
  config: '/configure',
  training: '/training',
  skills: '/skills',
  institution: '/institution',
  document: '/document',
};

export const rpPaths: Record<ReportView, string> = Object.fromEntries(
  (Object.keys(SEG) as ReportView[]).map((v) => [v, `${RP_BASE}${SEG[v]}`]),
) as Record<ReportView, string>;

export const RP_VIEWS: ReportView[] = ['overview', 'config', 'training', 'skills', 'institution', 'document'];

export function viewFromPath(pathname: string): ReportView {
  const p = pathname.replace(/\/+$/, '');
  return RP_VIEWS.find((v) => v !== 'overview' && p === `${RP_BASE}${SEG[v]}`) ?? 'overview';
}
