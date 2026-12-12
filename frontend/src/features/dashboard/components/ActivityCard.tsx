import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import type { ActivityIcon, DashboardStatus } from '../types';
import { CardEmpty, SkeletonLines } from './CardStates';
import styles from '../Dashboard.module.css';

export function ActivityCard({
  items,
  status,
  onReset,
}: {
  items: { id: string; icon: ActivityIcon }[];
  status: DashboardStatus;
  onReset: () => void;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.ac}`} aria-labelledby={titleId}>
      <div className={styles.ch}>
        <div>
          <h2 id={titleId}>{t('dashboard.activity.title')}</h2>
          <p className={styles.sub}>{t('dashboard.activity.subtitle')}</p>
        </div>
      </div>
      {status === 'loading' ? (
        <SkeletonLines rows={4} height={34} />
      ) : status === 'empty' ? (
        <CardEmpty onReset={onReset} />
      ) : (
        <ul className={styles.act}>
          {items.map((a) => (
            <li key={a.id}>
              <span className={styles.aic}>
                <Icon name={a.icon} size={18} />
              </span>
              <div>
                <b>{t(`dashboard.activity.items.${a.id}`)}</b>
                <span>{t(`dashboard.activity.areas.${a.id}`)}</span>
              </div>
              <time className={styles.actTime}>{t(`dashboard.activity.times.${a.id}`)}</time>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
