import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { DashboardStatus, ProgramProgress } from '../types';
import { TipBody, TipRow, useTipTarget } from '../tooltip';
import { CardEmpty, SkeletonLines } from './CardStates';
import styles from '../Dashboard.module.css';

function Row({ p, index }: { p: ProgramProgress; index: number }) {
  const { t } = useTranslation();
  const name = t(`dashboard.programs.${p.program}`);
  const tip = useTipTarget(
    <TipBody
      title={name}
      rows={
        <>
          <TipRow swatch="cmp" label={t('dashboard.completed')} value={p.completed} />
          <TipRow swatch="inp" label={t('dashboard.inProgress')} value={p.inProgress} />
          <TipRow swatch="nst" label={t('dashboard.notStarted')} value={p.notStarted} />
        </>
      }
      footer={
        <>
          <b className={styles.num}>{p.completedPct}%</b> {t('dashboard.done')} · {t('dashboard.sample')}
        </>
      }
    />,
  );
  return (
    <div
      className={styles.pgr}
      data-dim={!p.selected || undefined}
      tabIndex={0}
      role="group"
      aria-label={t('dashboard.progress.rowLabel', {
        name,
        c: p.completed,
        i: p.inProgress,
        n: p.notStarted,
      })}
      {...tip}
    >
      <div className={styles.pgt}>
        <span>{name}</span>
        <span className={styles.num}>{p.total}</span>
      </div>
      <div className={styles.stk}>
        <i className={styles.c} style={{ flex: p.completed, ['--i' as string]: index }} />
        <i className={styles.ip} style={{ flex: p.inProgress, ['--i' as string]: index }} />
        <i className={styles.n} style={{ flex: p.notStarted, ['--i' as string]: index }} />
      </div>
      <div className={styles.pgm}>
        <span>
          <b className={styles.num}>{p.completedPct}%</b> {t('dashboard.done')}
        </span>
      </div>
    </div>
  );
}

export function ProgressCard({
  progress,
  status,
  onReset,
}: {
  progress: ProgramProgress[];
  status: DashboardStatus;
  onReset: () => void;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.pg}`} aria-labelledby={titleId}>
      <div className={styles.ch}>
        <div>
          <h2 id={titleId}>{t('dashboard.progress.title')}</h2>
          <p className={styles.sub}>{t('dashboard.progress.subtitle')}</p>
        </div>
      </div>
      {status === 'loading' ? (
        <SkeletonLines rows={3} height={14} />
      ) : status === 'empty' ? (
        <CardEmpty onReset={onReset} />
      ) : (
        <>
          <div className={styles.legend}>
            <span>
              <i className={`${styles.sw} ${styles.cmp}`} />
              {t('dashboard.completed')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.inp}`} />
              {t('dashboard.inProgress')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.nst}`} />
              {t('dashboard.notStarted')}
            </span>
          </div>
          <div className={styles.pgList}>
            {progress.map((p, i) => (
              <Row key={p.program} p={p} index={i} />
            ))}
          </div>
        </>
      )}
    </section>
  );
}
