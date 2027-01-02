import { useRef } from 'react';
import type { AssessmentDataset } from '../assessments/types';
import { TIcon } from '../training/icons';
import { UnavailableButton } from '../training/ui';
import { hasFilters, type DatePreset, type Filters } from './metrics';
import { styles, tstyles, useAn, useAnNames } from './ui';

const PRESETS: DatePreset[] = ['all', 'd90', 'h1', 'h2', 'custom'];
const PRESET_KEY: Record<DatePreset, string> = {
  all: 'd_all',
  d90: 'd_90',
  h1: 'd_h1',
  h2: 'd_h2',
  custom: 'd_cu',
};

export function FilterBar({
  data,
  filters,
  onChange,
  onReset,
  programDisabled,
  scopeCount,
  pairCount,
}: {
  data: AssessmentDataset;
  filters: Filters;
  onChange: (patch: Partial<Filters>) => void;
  onReset: () => void;
  /** Program comparison replaces the global program filter with its own selection. */
  programDisabled: boolean;
  scopeCount: number;
  pairCount: number;
}) {
  const t = useAn();
  const nm = useAnNames(data);
  const searchRef = useRef<HTMLInputElement>(null);
  const active = hasFilters(filters, programDisabled);
  const cohorts = (Object.keys(data.cohorts) as (keyof typeof data.cohorts)[]).filter(
    (c) => !filters.programId || programDisabled || data.cohorts[c].programId === filters.programId,
  );
  const dpLabel =
    filters.datePreset === 'custom'
      ? `${filters.dateFrom || '…'} → ${filters.dateTo || '…'}`
      : t(PRESET_KEY[filters.datePreset]);

  const chips: { key: keyof Filters | 'dates'; label: string; clear: Partial<Filters> }[] = [];
  if (filters.datePreset !== 'all')
    chips.push({
      key: 'dates',
      label: `${t('f_date')}: ${dpLabel}`,
      clear: { datePreset: 'all', dateFrom: '', dateTo: '' },
    });
  if (filters.programId && !programDisabled)
    chips.push({ key: 'programId', label: nm.program(filters.programId), clear: { programId: '' } });
  if (filters.cohort)
    chips.push({
      key: 'cohort',
      label: nm.cohort(filters.cohort as keyof typeof data.cohorts),
      clear: { cohort: '' },
    });
  if (filters.skill)
    chips.push({
      key: 'skill',
      label: nm.skill(filters.skill as keyof typeof data.skills),
      clear: { skill: '' },
    });
  if (filters.query.trim())
    chips.push({ key: 'query', label: `“${filters.query.trim()}”`, clear: { query: '' } });

  return (
    <section className={`${tstyles.card} ${styles.fb}`} aria-label={t('f_l')}>
      <div className={styles.fr} role="search">
        <div className={styles.f}>
          <label className={styles.lb} htmlFor="an-f-date">
            {t('f_date')}
          </label>
          <span className={tstyles.qSel}>
            <select
              id="an-f-date"
              value={filters.datePreset}
              onChange={(e) => onChange({ datePreset: e.target.value as DatePreset })}
            >
              {PRESETS.map((p) => (
                <option key={p} value={p}>
                  {t(PRESET_KEY[p])}
                </option>
              ))}
            </select>
          </span>
        </div>
        {filters.datePreset === 'custom' ? (
          <>
            <div className={styles.f}>
              <label className={styles.lb} htmlFor="an-f-from">
                {t('d_from')}
              </label>
              <input
                id="an-f-from"
                className={styles.date}
                type="date"
                min="2026-01-01"
                max="2027-01-31"
                value={filters.dateFrom}
                onChange={(e) => onChange({ dateFrom: e.target.value })}
              />
            </div>
            <div className={styles.f}>
              <label className={styles.lb} htmlFor="an-f-to">
                {t('d_to')}
              </label>
              <input
                id="an-f-to"
                className={styles.date}
                type="date"
                min="2026-01-01"
                max="2027-01-31"
                value={filters.dateTo}
                onChange={(e) => onChange({ dateTo: e.target.value })}
              />
            </div>
          </>
        ) : null}
        <div className={styles.f}>
          <label className={styles.lb} htmlFor="an-f-prog">
            {t('f_prog')}
          </label>
          <span className={tstyles.qSel}>
            <select
              id="an-f-prog"
              value={programDisabled ? '' : filters.programId}
              disabled={programDisabled}
              title={programDisabled ? t('f_pdis') : undefined}
              onChange={(e) => onChange({ programId: e.target.value })}
            >
              <option value="">{t('a_prog')}</option>
              {data.programs.map((p) => (
                <option key={p.id} value={p.id}>
                  {nm.program(p.id)}
                </option>
              ))}
            </select>
          </span>
        </div>
        <div className={styles.f}>
          <label className={styles.lb} htmlFor="an-f-coh">
            {t('f_coh')}
          </label>
          <span className={tstyles.qSel}>
            <select
              id="an-f-coh"
              value={filters.cohort}
              onChange={(e) => onChange({ cohort: e.target.value })}
            >
              <option value="">{t('a_coh')}</option>
              {cohorts.map((c) => (
                <option key={c} value={c}>
                  {nm.cohort(c)}
                </option>
              ))}
            </select>
          </span>
        </div>
        <div className={styles.f}>
          <label className={styles.lb} htmlFor="an-f-skill">
            {t('f_sk')}
          </label>
          <span className={tstyles.qSel}>
            <select
              id="an-f-skill"
              value={filters.skill}
              onChange={(e) => onChange({ skill: e.target.value })}
            >
              <option value="">{t('a_sk')}</option>
              {(Object.keys(data.skills) as (keyof typeof data.skills)[]).map((k) => (
                <option key={k} value={k}>
                  {nm.skill(k)}
                </option>
              ))}
            </select>
          </span>
        </div>
        <div className={`${styles.f} ${styles.grow}`}>
          <label className={styles.lb} htmlFor="an-f-q">
            {t('f_q')}
          </label>
          <div className={tstyles.qFld}>
            <TIcon name="search" />
            <input
              id="an-f-q"
              ref={searchRef}
              type="search"
              autoComplete="off"
              placeholder={t('a_search')}
              value={filters.query}
              onChange={(e) => onChange({ query: e.target.value })}
            />
            {filters.query ? (
              <button
                type="button"
                className={tstyles.clr}
                aria-label={t('f_clr')}
                onClick={() => {
                  onChange({ query: '' });
                  searchRef.current?.focus();
                }}
              >
                <TIcon name="close" />
              </button>
            ) : null}
          </div>
        </div>
        <div className={styles.push}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            disabled={!active}
            onClick={onReset}
          >
            <TIcon name="retry" />
            {t('f_reset')}
          </button>
          <UnavailableButton label={t('f_exp')} tone="gh" plain />
        </div>
      </div>
      <div className={styles.sum}>
        <span role="status">
          <b>{t('enr', { count: scopeCount })}</b> · <b>{t('np', { count: pairCount })}</b>
        </span>
        {chips.map((c) => (
          <span key={c.key} className={tstyles.chip}>
            {c.label}
            <button
              type="button"
              className={styles.rm}
              aria-label={`${t('f_rm')}: ${c.label}`}
              onClick={() => onChange(c.clear)}
            >
              <TIcon name="close" />
            </button>
          </span>
        ))}
        <span className={styles.note}>
          <TIcon name="info" /> {t('f_note')}
        </span>
      </div>
    </section>
  );
}
