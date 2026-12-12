import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import styles from '../Dashboard.module.css';

/** Illustrative placeholder only: no analysis, prediction or recommendation is shown. Identical in every state. */
export function AiInsightsCard({ onUnavailable }: { onUnavailable?: () => void }) {
  const { t } = useTranslation();
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.ai}`} aria-labelledby={titleId}>
      <span className={styles.orb} aria-hidden="true" />
      <div className={styles.aih}>
        <span className={styles.spk}>
          <Icon name="ai" size={18} />
        </span>
        <div>
          <h2 id={titleId}>{t('dashboard.ai.title')}</h2>
          <span className={styles.badge}>{t('dashboard.ai.badge')}</span>
        </div>
      </div>
      <div className={styles.stack} aria-hidden="true">
        <div className={`${styles.gcard} ${styles.g1}`}>
          <i className={styles.gdot} />
          <div>
            <div className={styles.gl} style={{ inlineSize: '78%' }} />
            <div className={styles.gl} style={{ inlineSize: '52%', marginBlockStart: 7 }} />
          </div>
        </div>
        <div className={`${styles.gcard} ${styles.g2}`}>
          <i className={styles.gdot} />
          <div>
            <div className={styles.gl} style={{ inlineSize: '66%' }} />
            <div className={styles.gl} style={{ inlineSize: '40%', marginBlockStart: 7 }} />
          </div>
        </div>
      </div>
      <p className={styles.aiText}>{t('dashboard.ai.text')}</p>
      <button type="button" className={styles.btnG} aria-disabled="true" onClick={onUnavailable}>
        {t('dashboard.ai.button')}
      </button>
    </section>
  );
}
