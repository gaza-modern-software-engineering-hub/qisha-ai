import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router';
import type { AssessmentDataset } from '../assessments/types';
import { INSIGHTS, THEME_KEYS } from './fixtures/syntheticInsights';
import { NO_AI_FILTERS, type AiFilters, type InsightType, type ReviewStatus, type TextLang } from './types';

const TYPES: InsightType[] = ['pred', 'nlp', 'rec'];
const STATUSES: ReviewStatus[] = ['needs', 'reviewed', 'deferred', 'dismissed'];
const LANGS: TextLang[] = ['ar', 'en'];
const FACTOR_KEYS = ['fa1', 'fa2', 'fa3', 'fa4'];

export interface AiSelection {
  /** Cohort selected in Predictive. */
  pc: string;
  /** Insight selected in Explainable AI. */
  xc: string;
  /** Contributing factor selected in Explainable AI. */
  xf: string;
  /** Theme selected in NLP. */
  th: string;
  /** Recommendation to open in Recommendations. */
  open: string;
}

const SEL_KEYS = ['pc', 'xc', 'xf', 'th', 'open'] as const;

/**
 * Filters and selections live in the URL so a view is shareable and survives tab changes. Unknown or stale values are
 * dropped instead of being trusted, so a hand-edited link can never break a view.
 */
export function parseAi(
  params: URLSearchParams,
  data: AssessmentDataset,
): { filters: AiFilters; selection: AiSelection } {
  const prog = params.get('prog') ?? 'all';
  const coh = params.get('coh') ?? 'all';
  const ty = params.get('ty') as InsightType | null;
  const rs = params.get('rs') as ReviewStatus | null;
  const lang = params.get('lang') as TextLang | null;
  const pick = (k: string, ok: (v: string) => boolean) => {
    const v = params.get(k) ?? '';
    return ok(v) ? v : '';
  };
  return {
    filters: {
      prog: data.programs.some((p) => p.id === prog) ? prog : 'all',
      coh: Object.hasOwn(data.cohorts, coh) ? coh : 'all',
      ty: ty && TYPES.includes(ty) ? ty : 'all',
      rs: rs && STATUSES.includes(rs) ? rs : 'all',
      q: (params.get('q') ?? '').slice(0, 80),
      lang: lang && LANGS.includes(lang) ? lang : 'all',
    },
    selection: {
      pc: pick('pc', (v) => Object.hasOwn(data.cohorts, v)),
      xc: pick('xc', (v) => INSIGHTS.some((i) => i.id === v && i.ty === 'pred')),
      xf: pick('xf', (v) => FACTOR_KEYS.includes(v)),
      th: pick('th', (v) => (THEME_KEYS as readonly string[]).includes(v)),
      open: pick('open', (v) => INSIGHTS.some((i) => i.id === v && i.ty === 'rec')),
    },
  };
}

export function useAiParams(data: AssessmentDataset) {
  const [params, setParams] = useSearchParams();
  const parsed = useMemo(() => parseAi(params, data), [params, data]);

  const update = useCallback(
    (patch: Partial<AiFilters>) => {
      setParams(
        (cur) => {
          const next = new URLSearchParams(cur);
          for (const [k, v] of Object.entries(patch) as [keyof AiFilters, string][]) {
            if (v === '' || v === NO_AI_FILTERS[k]) next.delete(k);
            else next.set(k, v);
          }
          // The cohort list depends on the program: drop a cohort that no longer belongs to it.
          const prog = next.get('prog');
          const coh = next.get('coh');
          if (
            prog &&
            coh &&
            Object.hasOwn(data.cohorts, coh) &&
            data.cohorts[coh as keyof typeof data.cohorts].programId !== prog
          )
            next.delete('coh');
          return next;
        },
        { replace: true },
      );
    },
    [setParams, data],
  );

  const select = useCallback(
    (patch: Partial<AiSelection>) => {
      setParams(
        (cur) => {
          const next = new URLSearchParams(cur);
          for (const k of SEL_KEYS) {
            const v = patch[k];
            if (v === undefined) continue;
            if (v === '') next.delete(k);
            else next.set(k, v);
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );

  const reset = useCallback(() => {
    setParams(
      (cur) => {
        const next = new URLSearchParams(cur);
        for (const k of Object.keys(NO_AI_FILTERS)) next.delete(k);
        return next;
      },
      { replace: true },
    );
  }, [setParams]);

  return {
    filters: parsed.filters,
    selection: parsed.selection,
    update,
    select,
    reset,
    search: params.toString(),
  };
}
