import type { AssessmentDataset } from '../assessments/types';
import { TYPE_BY_ID } from './catalog';
import {
  cohortsFor,
  scopedEnrolments,
  summarise,
  coverageOf,
  validate,
  warningsFor,
  type Warning,
} from './model';
import type { ReportConfig, ReportTypeId, ReportView } from './types';
import type { Ctx } from './ui';

/** Locale key of each missing-data warning. */
export const WARNING_KEY = {
  no_enrolments: 'mw_zero',
  not_started: 'mw_np',
  no_pre: 'mw_nopre',
  no_post: 'mw_nopost',
  low_pairs: 'mw_low',
  skills_unscored: 'mw_sk',
} as const;

/** Which report screen shows a type. */
export const viewForType = (type: ReportTypeId): ReportView =>
  TYPE_BY_ID[type].group === 'skills'
    ? 'skills'
    : TYPE_BY_ID[type].group === 'institution'
      ? 'institution'
      : 'training';

export function periodLabel(ctx: Ctx, p: ReportConfig['period']): string {
  const { t } = ctx;
  if (p.preset === 'custom') return p.from && p.to ? `${p.from} → ${p.to}` : t('d_cu');
  return t({ all: 'd_all', d90: 'd_90', h1: 'd_h1', h2: 'd_h2', custom: 'd_cu' }[p.preset]);
}

export function scopeLabel(ctx: Ctx, c: ReportConfig): string {
  const a = c.programId === 'all' ? ctx.t('a_all_p') : ctx.names.program(c.programId);
  return a + (c.cohort === 'all' ? '' : ` · ${ctx.names.cohort(c.cohort)}`);
}

export const defaultTitle = (ctx: Ctx, c: ReportConfig): string =>
  `${ctx.t(`ty_${c.type}`)} — ${c.programId === 'all' ? ctx.t('a_all_p') : ctx.names.program(c.programId)}`;

export const reportTitle = (ctx: Ctx, c: ReportConfig): string => c.title ?? defaultTitle(ctx, c);

/** Everything derived from one configuration, computed once per render by the screens. */
export function analyse(data: AssessmentDataset, c: ReportConfig) {
  const es = scopedEnrolments(data, c);
  const sum = summarise(data, es);
  const cov = coverageOf(es);
  const warnings: Warning[] = warningsFor(data, c, cov, sum.agg);
  return { es, sum, cov, warnings, issues: validate(data, c), cohorts: cohortsFor(data, c.programId) };
}
export type Analysis = ReturnType<typeof analyse>;
