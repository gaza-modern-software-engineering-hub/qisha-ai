import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon, type IconName } from '../../../components/shell/icons';
import styles from '../Dashboard.module.css';

const ACTIONS: { id: 'import' | 'programs' | 'assessments' | 'reports'; icon: IconName }[] = [
  { id: 'import', icon: 'import' },
  { id: 'programs', icon: 'programs' },
  { id: 'assessments', icon: 'assessments' },
  { id: 'reports', icon: 'reports' },
];

/** Four shortcut tiles. No behaviour is defined, so they report `aria-disabled` and call `onAction` only if provided. */
export function QuickActions({ onAction }: { onAction?: (id: string) => void }) {
  const { t } = useTranslation();
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.qa}`} aria-labelledby={titleId}>
      <div className={styles.ch}>
        <div>
          <h2 id={titleId}>{t('dashboard.quick.title')}</h2>
          <p className={styles.sub}>{t('dashboard.quick.subtitle')}</p>
        </div>
      </div>
      <div className={styles.qg}>
        {ACTIONS.map((a) => (
          <button
            key={a.id}
            type="button"
            className={styles.qb}
            aria-disabled="true"
            onClick={() => onAction?.(a.id)}
          >
            <span className={styles.qi}>
              <Icon name={a.icon} size={18} />
            </span>
            <span className={styles.qbText}>
              <b>{t(`dashboard.quick.items.${a.id}.title`)}</b>
              <span>{t(`dashboard.quick.items.${a.id}.hint`)}</span>
            </span>
            <Icon name="arrow" className={styles.qbArr} size={20} />
          </button>
        ))}
      </div>
    </section>
  );
}
