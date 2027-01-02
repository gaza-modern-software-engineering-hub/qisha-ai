import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import styles from '../Dashboard.module.css';

export function SkeletonLines({ rows, height = 16 }: { rows: number; height?: number }) {
  return (
    <div className={styles.skeletons} aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className={styles.sk} style={{ blockSize: height, inlineSize: `${100 - i * 9}%` }} />
      ))}
    </div>
  );
}

export function CardEmpty({ onReset }: { onReset: () => void }) {
  const { t } = useTranslation();
  return (
    <div className={styles.empty}>
      <Icon name="empty" className={styles.emptyIcon} size={64} />
      <b>{t('dashboard.states.empty')}</b>
      <span>{t('dashboard.states.emptyHint')}</span>
      <button type="button" className={styles.btnS} onClick={onReset}>
        {t('dashboard.states.reset')}
      </button>
    </div>
  );
}
