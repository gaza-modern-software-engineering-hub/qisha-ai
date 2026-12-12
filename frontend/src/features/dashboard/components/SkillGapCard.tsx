import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import type { DashboardStatus, SkillRow } from '../types';
import { TipBody, TipRow, useTipTarget } from '../tooltip';
import { CardEmpty, SkeletonLines } from './CardStates';
import styles from '../Dashboard.module.css';

function Row({ row, index, reference }: { row: SkillRow; index: number; reference: number }) {
  const { t } = useTranslation();
  const name = t(`dashboard.skills.names.${row.skill}`);
  const tip = useTipTarget(
    <TipBody
      title={name}
      rows={
        <>
          <TipRow swatch="cmp" label={t('dashboard.skills.current')} value={row.value} />
          <TipRow swatch="ref" label={t('dashboard.skills.reference')} value={reference} />
        </>
      }
      footer={
        <>
          {t('dashboard.skills.gap')} <b className={styles.num}>{row.gap}</b> {t('dashboard.pts')} ·{' '}
          {t('dashboard.sample')}
        </>
      }
    />,
  );
  return (
    <div
      className={styles.skr}
      tabIndex={0}
      role="group"
      aria-label={t('dashboard.skills.rowLabel', { name, value: row.value, ref: reference, gap: row.gap })}
      {...tip}
    >
      <div className={styles.skt}>
        <span className={styles.nm}>{name}</span>
        <span className={`${styles.vv} ${styles.num}`}>
          <b>{row.value}</b> / {reference}
          <i className={styles.chip}>{row.gap > 0 ? `−${row.gap}` : '0'}</i>
        </span>
      </div>
      <div className={styles.trk}>
        <i className={styles.fill} style={{ inlineSize: `${row.value}%`, ['--i' as string]: index }} />
        <i className={styles.refTick} style={{ insetInlineStart: `${reference}%` }} />
      </div>
    </div>
  );
}

export function SkillGapCard({
  skills,
  reference,
  status,
  onReset,
}: {
  skills: SkillRow[];
  reference: number;
  status: DashboardStatus;
  onReset: () => void;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.sg}`} aria-labelledby={titleId}>
      <div className={styles.ch}>
        <div>
          <h2 id={titleId}>{t('dashboard.skills.title')}</h2>
          <p className={styles.sub}>{t('dashboard.skills.subtitle')}</p>
        </div>
      </div>
      {status === 'loading' ? (
        <SkeletonLines rows={6} height={12} />
      ) : status === 'empty' ? (
        <CardEmpty onReset={onReset} />
      ) : (
        <>
          <div className={styles.legend}>
            <span>
              <i className={`${styles.sw} ${styles.cmp}`} />
              {t('dashboard.skills.current')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.ref}`} />
              {t('dashboard.skills.reference')}
            </span>
          </div>
          <div className={styles.skList}>
            {skills.map((r, i) => (
              <Row key={r.skill} row={r} index={i} reference={reference} />
            ))}
          </div>
        </>
      )}
      <p className={styles.fn}>
        <Icon name="info" size={15} />
        <span>{t('dashboard.skills.footnote')}</span>
      </p>
    </section>
  );
}
