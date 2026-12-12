import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon, type IconName } from '../../../components/shell/icons';
import { useReducedMotion } from '../../login/useReducedMotion';
import type { DashboardModel, DashboardStatus, ProgramKey } from '../types';
import { TipBody, TipRow, useTipTarget } from '../tooltip';
import styles from '../Dashboard.module.css';

/** Counts up to `to` over 800ms when `animate` is on; otherwise shows the final value immediately. */
function CountUp({ to, animate }: { to: number; animate: boolean }) {
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    if (!animate) return;
    let raf = 0;
    const t0 = performance.now();
    const step = (now: number) => {
      const p = Math.min(1, (now - t0) / 800);
      setProgress(1 - Math.pow(1 - p, 3));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [to, animate]);
  const shown = animate ? Math.round(to * progress) : to;
  return (
    <>
      <span aria-hidden="true">{shown}</span>
      <span className={styles.srOnly}>{to}</span>
    </>
  );
}

function Viz({
  kind,
  label,
  tip,
  children,
}: {
  kind: 'bar' | 'cols';
  label: string;
  tip: ReactNode;
  children: ReactNode;
}) {
  const target = useTipTarget(tip);
  return (
    <div className={styles.kviz} data-kind={kind} tabIndex={0} role="img" aria-label={label} {...target}>
      {children}
    </div>
  );
}

interface KpiShellProps {
  icon: IconName;
  title: string;
  helper: string;
  status: DashboardStatus;
  value: ReactNode;
  viz: ReactNode;
}

function KpiShell({ icon, title, helper, status, value, viz }: KpiShellProps) {
  return (
    <section className={`${styles.card} ${styles.kpi}`} aria-label={title}>
      <div className={styles.kh}>
        <span className={styles.kic}>
          <Icon name={icon} size={17} />
        </span>
        <span>{title}</span>
      </div>
      {status === 'loading' ? (
        <>
          <div
            className={styles.sk}
            style={{ blockSize: 34, inlineSize: '60%', marginBlockStart: 16 }}
            aria-hidden="true"
          />
          <div
            className={styles.sk}
            style={{ blockSize: 12, inlineSize: '80%', marginBlockStart: 12 }}
            aria-hidden="true"
          />
        </>
      ) : status === 'empty' ? (
        <>
          <div className={styles.kv}>
            <span className={styles.num}>—</span>
          </div>
          <div className={styles.ks}>{helper}</div>
        </>
      ) : (
        <>
          <div className={styles.kv}>{value}</div>
          <div className={styles.ks}>{helper}</div>
          {viz}
        </>
      )}
    </section>
  );
}

export function KpiCards({
  model,
  status,
  animate,
}: {
  model: DashboardModel;
  status: DashboardStatus;
  animate: boolean;
}) {
  const { t } = useTranslation();
  const reduced = useReducedMotion();
  const count = animate && !reduced;
  const { kpis, progress, cohorts, completionTotals } = model;
  const pts = t('dashboard.pts');
  const sample = t('dashboard.sample');
  const pname = (p: ProgramKey) => t(`dashboard.programs.${p}`);

  const participantsLabel = `${t('dashboard.kpi.participants.title')}: ${progress.map((p) => `${pname(p.program)} ${p.total}`).join(', ')}`;
  const pairedLabel = `${t('dashboard.kpi.paired.title')}: ${t('dashboard.paired')} ${kpis.paired}, ${t('dashboard.unpaired')} ${kpis.unpaired}`;
  const medianLabel = `${t('dashboard.kpi.median.title')}: ${cohorts.map((c) => `${c.cohort} +${c.change}`).join(', ')}`;
  const completionLabel = `${t('dashboard.kpi.completion.title')}: ${t('dashboard.completed')} ${completionTotals.completed}, ${t('dashboard.inProgress')} ${completionTotals.inProgress}, ${t('dashboard.notStarted')} ${completionTotals.notStarted}`;
  const maxChange = Math.max(...cohorts.map((c) => c.change)) * 1.08;

  return (
    <>
      <KpiShell
        icon="participants"
        title={t('dashboard.kpi.participants.title')}
        helper={t('dashboard.kpi.participants.helper')}
        status={status}
        value={
          <span className={styles.num}>
            <CountUp to={kpis.participants} animate={count} />
          </span>
        }
        viz={
          <Viz
            kind="bar"
            label={participantsLabel}
            tip={
              <TipBody
                title={t('dashboard.kpi.participants.title')}
                rows={progress.map((p, i) => (
                  <TipRow key={p.program} swatch={`s${i + 1}`} label={pname(p.program)} value={p.total} />
                ))}
                footer={sample}
              />
            }
          >
            {progress.map((p, i) => (
              <i
                key={p.program}
                className={`${styles[`s${i + 1}`]} ${p.selected ? '' : styles.dim}`}
                style={{ flex: p.total, ['--i' as string]: i }}
              />
            ))}
          </Viz>
        }
      />
      <KpiShell
        icon="assessments"
        title={t('dashboard.kpi.paired.title')}
        helper={t('dashboard.kpi.paired.helper')}
        status={status}
        value={
          <span className={styles.num}>
            <CountUp to={kpis.paired} animate={count} />
          </span>
        }
        viz={
          <Viz
            kind="bar"
            label={pairedLabel}
            tip={
              <TipBody
                title={t('dashboard.kpi.paired.title')}
                rows={
                  <>
                    <TipRow swatch="cmp" label={t('dashboard.paired')} value={kpis.paired} />
                    <TipRow swatch="nst" label={t('dashboard.unpaired')} value={kpis.unpaired} />
                  </>
                }
                footer={sample}
              />
            }
          >
            <i className={styles.a} style={{ flex: kpis.paired, ['--i' as string]: 0 }} />
            <i className={styles.c} style={{ flex: Math.max(kpis.unpaired, 0.0001), ['--i' as string]: 1 }} />
          </Viz>
        }
      />
      <KpiShell
        icon="trend"
        title={t('dashboard.kpi.median.title')}
        helper={t('dashboard.kpi.median.helper')}
        status={status}
        value={
          <>
            <span className={styles.num}>
              +<CountUp to={kpis.medianChange} animate={count} />
            </span>
            <small className={styles.kvUnit}>{pts}</small>
          </>
        }
        viz={
          <Viz
            kind="cols"
            label={medianLabel}
            tip={
              <TipBody
                title={t('dashboard.kpi.median.title')}
                rows={cohorts.map((c, i) => (
                  <TipRow
                    key={c.cohort}
                    swatch={i === cohorts.length - 1 ? 'lat' : 'post'}
                    label={`${t('dashboard.cohort')} ${c.cohort}`}
                    value={`+${c.change}`}
                  />
                ))}
                footer={`${t('dashboard.latest')} · ${sample}`}
              />
            }
          >
            {cohorts.map((c, i) => (
              <i
                key={c.cohort}
                className={i === cohorts.length - 1 ? styles.lt : undefined}
                style={{ blockSize: `${Math.round((c.change / maxChange) * 100)}%`, ['--i' as string]: i }}
              />
            ))}
          </Viz>
        }
      />
      <KpiShell
        icon="check"
        title={t('dashboard.kpi.completion.title')}
        helper={t('dashboard.kpi.completion.helper')}
        status={status}
        value={
          <span className={styles.num}>
            <CountUp to={kpis.completionRate} animate={count} />%
          </span>
        }
        viz={
          <Viz
            kind="bar"
            label={completionLabel}
            tip={
              <TipBody
                title={t('dashboard.kpi.completion.title')}
                rows={
                  <>
                    <TipRow
                      swatch="cmp"
                      label={t('dashboard.completed')}
                      value={completionTotals.completed}
                    />
                    <TipRow
                      swatch="inp"
                      label={t('dashboard.inProgress')}
                      value={completionTotals.inProgress}
                    />
                    <TipRow
                      swatch="nst"
                      label={t('dashboard.notStarted')}
                      value={completionTotals.notStarted}
                    />
                  </>
                }
                footer={sample}
              />
            }
          >
            <i
              className={styles.a}
              style={{ flex: Math.max(completionTotals.completed, 0.0001), ['--i' as string]: 0 }}
            />
            <i
              className={styles.b}
              style={{ flex: Math.max(completionTotals.inProgress, 0.0001), ['--i' as string]: 1 }}
            />
            <i
              className={styles.c}
              style={{ flex: Math.max(completionTotals.notStarted, 0.0001), ['--i' as string]: 2 }}
            />
          </Viz>
        }
      />
    </>
  );
}
