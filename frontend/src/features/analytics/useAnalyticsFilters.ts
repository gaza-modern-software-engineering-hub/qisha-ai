import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router';
import type { AssessmentDataset } from '../assessments/types';
import { NO_FILTERS, type DatePreset, type Filters } from './metrics';

const PRESETS: DatePreset[] = ['all', 'd90', 'h1', 'h2', 'custom'];
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const validDate = (v: string) => ISO.test(v) && !Number.isNaN(Date.parse(v));

/**
 * Filters live in the URL (?dp=d90&program=PRG-01&cohort=A&skill=planning&q=…) so a view is shareable. Unknown or
 * stale values are dropped instead of being trusted, so a hand-edited link can never break a view.
 */
export function parseFilters(params: URLSearchParams, data: AssessmentDataset): Filters {
  const dp = params.get('dp') as DatePreset | null;
  const program = params.get('program') ?? '';
  const cohort = params.get('cohort') ?? '';
  const skill = params.get('skill') ?? '';
  const from = params.get('from') ?? '';
  const to = params.get('to') ?? '';
  const datePreset = dp && PRESETS.includes(dp) ? dp : 'all';
  const cohortOk = Object.hasOwn(data.cohorts, cohort);
  return {
    ...NO_FILTERS,
    datePreset,
    dateFrom: datePreset === 'custom' && validDate(from) ? from : '',
    dateTo: datePreset === 'custom' && validDate(to) ? to : '',
    programId: data.programs.some((p) => p.id === program) ? program : '',
    cohort: cohortOk ? cohort : '',
    skill: Object.hasOwn(data.skills, skill) ? skill : '',
    query: (params.get('q') ?? '').slice(0, 80),
  };
}

const KEYS: Record<keyof Filters, string> = {
  datePreset: 'dp',
  dateFrom: 'from',
  dateTo: 'to',
  programId: 'program',
  cohort: 'cohort',
  skill: 'skill',
  query: 'q',
};

export function useAnalyticsFilters(data: AssessmentDataset) {
  const [params, setParams] = useSearchParams();
  const filters = useMemo(() => parseFilters(params, data), [params, data]);
  const update = useCallback(
    (patch: Partial<Filters>) => {
      setParams(
        (cur) => {
          const next = new URLSearchParams(cur);
          for (const [k, v] of Object.entries(patch) as [keyof Filters, string][]) {
            const name = KEYS[k];
            if (v === '' || (k === 'datePreset' && v === 'all')) next.delete(name);
            else next.set(name, v);
          }
          // The cohort list depends on the program: drop a cohort that no longer belongs to it.
          const prog = next.get('program');
          const coh = next.get('cohort');
          if (
            prog &&
            coh &&
            Object.hasOwn(data.cohorts, coh) &&
            data.cohorts[coh as keyof typeof data.cohorts].programId !== prog
          )
            next.delete('cohort');
          if (next.get('dp') !== 'custom') {
            next.delete('from');
            next.delete('to');
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams, data],
  );
  const reset = useCallback(() => setParams(new URLSearchParams(), { replace: true }), [setParams]);
  return { filters, update, reset };
}
