import type { AiView } from './types';

/** Development-preview routes (the module has no production route). */
export const aiPaths: Record<AiView, string> = {
  overview: '/dev/ai-insights-preview',
  predictive: '/dev/ai-insights-preview/predictions',
  nlp: '/dev/ai-insights-preview/nlp',
  recs: '/dev/ai-insights-preview/recommendations',
  explain: '/dev/ai-insights-preview/explainability',
  readiness: '/dev/ai-insights-preview/readiness',
};

export function viewFromPath(pathname: string): AiView {
  const p = pathname.replace(/\/+$/, '');
  return (Object.keys(aiPaths) as AiView[]).find((v) => aiPaths[v] === p) ?? 'overview';
}
