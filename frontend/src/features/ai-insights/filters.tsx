import { useRef } from 'react';
import { TIcon } from '../../components/icons/TIcon';
import { LocalNote, ai, an, tstyles, useAi, useAnNames } from './ui';
import { cohortKeys, hasAiFilters } from './model';
import type { AssessmentDataset } from '../assessments/types';
import type { AiFilters, InsightType, ReviewStatus, TextLang } from './types';

function Sel({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
}) {
  return (
    <div className={an.f}>
      <label className={an.lb} htmlFor={id}>
        {label}
      </label>
      <span className={tstyles.qSel}>
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}

export interface FilterOpts {
  type?: boolean;
  rs?: boolean;
  lang?: boolean;
  /** Number of insights matching (shown as the status line). */
  count?: number;
}

/** Program / cohort / type / review-status / text-language filters and search. State lives in the URL. */
export function AiFilterBar({
  data,
  filters,
  onChange,
  onReset,
  opts,
}: {
  data: AssessmentDataset;
  filters: AiFilters;
  onChange: (patch: Partial<AiFilters>) => void;
  onReset: () => void;
  opts: FilterOpts;
}) {
  const t = useAi();
  const nm = useAnNames(data);
  const searchRef = useRef<HTMLInputElement>(null);
  const cohorts = cohortKeys(data).filter(
    (c) => filters.prog === 'all' || data.cohorts[c].programId === filters.prog,
  );
  const programsWithCohorts = data.programs.filter((p) =>
    cohortKeys(data).some((c) => data.cohorts[c].programId === p.id),
  );
  return (
    <section className={`${tstyles.card} ${an.fb}`} aria-label={t('f_l')}>
      <div className={an.fr} role="search">
        <Sel
          id="ai-f-prog"
          label={t('f_prog')}
          value={filters.prog}
          onChange={(v) => onChange({ prog: v })}
          options={[
            ['all', t('a_prog')],
            ...programsWithCohorts.map((p): [string, string] => [p.id, nm.program(p.id)]),
          ]}
        />
        <Sel
          id="ai-f-coh"
          label={t('f_coh')}
          value={filters.coh}
          onChange={(v) => onChange({ coh: v })}
          options={[['all', t('a_coh')], ...cohorts.map((c): [string, string] => [c, nm.cohort(c)])]}
        />
        {opts.type ? (
          <Sel
            id="ai-f-ty"
            label={t('f_type')}
            value={filters.ty}
            onChange={(v) => onChange({ ty: v as InsightType | 'all' })}
            options={[
              ['all', t('a_type')],
              ['pred', t('ty_pred')],
              ['nlp', t('ty_nlp')],
              ['rec', t('ty_rec')],
            ]}
          />
        ) : null}
        {opts.rs ? (
          <Sel
            id="ai-f-rs"
            label={t('f_rs')}
            value={filters.rs}
            onChange={(v) => onChange({ rs: v as ReviewStatus | 'all' })}
            options={[
              ['all', t('a_rs')],
              ['needs', t('rs_needs')],
              ['reviewed', t('rs_reviewed')],
              ['deferred', t('rs_deferred')],
              ['dismissed', t('rs_dismissed')],
            ]}
          />
        ) : null}
        {opts.lang ? (
          <Sel
            id="ai-f-lang"
            label={t('f_lang')}
            value={filters.lang}
            onChange={(v) => onChange({ lang: v as TextLang | 'all' })}
            options={[
              ['all', t('a_lang')],
              ['ar', t('lang_ar')],
              ['en', t('lang_en')],
            ]}
          />
        ) : null}
        <div className={`${an.f} ${an.grow}`}>
          <label className={an.lb} htmlFor="ai-f-q">
            {t('f_q')}
          </label>
          <div className={tstyles.qFld}>
            <TIcon name="search" />
            <input
              id="ai-f-q"
              ref={searchRef}
              type="search"
              autoComplete="off"
              placeholder={t('search')}
              value={filters.q}
              onChange={(e) => onChange({ q: e.target.value })}
            />
            {filters.q ? (
              <button
                type="button"
                className={tstyles.clr}
                aria-label={t('f_clr')}
                onClick={() => {
                  onChange({ q: '' });
                  searchRef.current?.focus();
                }}
              >
                <TIcon name="close" />
              </button>
            ) : null}
          </div>
        </div>
        <div className={an.push}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            disabled={!hasAiFilters(filters)}
            onClick={onReset}
          >
            <TIcon name="retry" />
            {t('f_reset')}
          </button>
        </div>
      </div>
      {opts.count !== undefined ? (
        <div className={ai.sum2}>
          <span role="status">
            <b>{t('f_sum', { count: opts.count })}</b>
          </span>
          <LocalNote />
        </div>
      ) : null}
    </section>
  );
}
