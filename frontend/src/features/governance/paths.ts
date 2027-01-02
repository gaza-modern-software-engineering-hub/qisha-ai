import type { GovView } from './types';

/** Development-preview routes. The module has no production route yet. */
export const GV_BASE = '/dev/governance-preview';

const SEG: Record<GovView, string> = {
  overview: '',
  data: '/data',
  privacy: '/privacy',
  access: '/access',
  model: '/model',
  audit: '/audit',
  policy: '/policy',
};

export const gvPath = (v: GovView): string => `${GV_BASE}${SEG[v]}`;

export const GV_ROUTE_VIEWS: GovView[] = [
  'overview',
  'data',
  'privacy',
  'access',
  'model',
  'audit',
  'policy',
];

export function viewFromPath(pathname: string): GovView {
  const p = pathname.replace(/\/+$/, '');
  return GV_ROUTE_VIEWS.find((v) => v !== 'overview' && p === `${GV_BASE}${SEG[v]}`) ?? 'overview';
}
