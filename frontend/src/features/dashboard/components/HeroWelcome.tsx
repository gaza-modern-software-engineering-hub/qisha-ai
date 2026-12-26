import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import type { DashboardFilters, PeriodKey, ProgramFilter } from '../types';
import styles from '../Dashboard.module.css';

const PERIODS: PeriodKey[] = ['30d', '90d', '12m'];
const PROGRAMS: ProgramFilter[] = ['all', 'p1', 'p2', 'p3'];

export interface HeroWelcomeProps {
  filters: DashboardFilters;
  onChange: (next: DashboardFilters) => void;
}

export function HeroWelcome({ filters, onChange }: HeroWelcomeProps) {
  const { t } = useTranslation();
  const uid = useId();
  const periodLabel = `${uid}-period`;
  const programId = `${uid}-program`;
  return (
    <section className={styles.hero} aria-labelledby={`${uid}-h1`}>
      <div className={styles.heroText}>
        <span className={styles.kicker}>
          <i aria-hidden="true" />
          {t('dashboard.kicker')}
        </span>
        <h1 id={`${uid}-h1`} className={styles.heroTitle}>
          {t('dashboard.welcome1')} <em>{t('dashboard.welcome2')}</em>
        </h1>
        <p className={styles.heroSub}>{t('dashboard.subtitle')}</p>
      </div>
      <div className={styles.filters} role="group" aria-label={t('dashboard.filters')}>
        <div className={styles.field}>
          <span id={periodLabel} className={styles.fieldLabel}>
            {t('dashboard.period')}
          </span>
          <div className={styles.seg} role="group" aria-labelledby={periodLabel}>
            {PERIODS.map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={filters.period === p}
                onClick={() => filters.period !== p && onChange({ ...filters, period: p })}
              >
                {t(`dashboard.periods.${p}`)}
              </button>
            ))}
          </div>
        </div>
        <div className={styles.field}>
          <label htmlFor={programId} className={styles.fieldLabel}>
            {t('dashboard.program')}
          </label>
          <div className={styles.selectWrap}>
            <select
              id={programId}
              className={styles.select}
              value={filters.program}
              onChange={(e) => onChange({ ...filters, program: e.target.value as ProgramFilter })}
            >
              {PROGRAMS.map((p) => (
                <option key={p} value={p}>
                  {t(`dashboard.programs.${p}`)}
                </option>
              ))}
            </select>
            <Icon name="chevronDown" className={styles.selectIcon} size={18} />
          </div>
        </div>
      </div>
    </section>
  );
}
