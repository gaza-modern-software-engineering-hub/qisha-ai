import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from '../../../components/shell/icons';
import type { CohortPoint, DashboardStatus } from '../types';
import { TipBody, TipRow, useTipTarget } from '../tooltip';
import { useElementWidth } from '../useElementWidth';
import { CardEmpty } from './CardStates';
import styles from '../Dashboard.module.css';

type View = 'chart' | 'table';

function barPath(x: number, y: number, w: number, h: number, r: number) {
  const rr = Math.min(r, h, w / 2);
  return `M${x} ${y + h}V${y + rr}Q${x} ${y} ${x + rr} ${y}H${x + w - rr}Q${x + w} ${y} ${x + w} ${y + rr}V${y + h}Z`;
}

interface GroupProps {
  c: CohortPoint;
  i: number;
  geom: { L: number; Tp: number; ih: number; gw: number; bw: number; H: number };
  y: (v: number) => number;
}

function CohortGroup({ c, i, geom, y }: GroupProps) {
  const { t } = useTranslation();
  const { L, Tp, ih, gw, bw, H } = geom;
  const cx = L + gw * i + gw / 2;
  const tip = useTipTarget(
    <TipBody
      title={`${t('dashboard.cohort')} ${c.cohort}`}
      rows={
        <>
          <TipRow swatch="pre" label={t('dashboard.prepost.pre')} value={c.pre} />
          <TipRow swatch="post" label={t('dashboard.prepost.post')} value={c.post} />
        </>
      }
      footer={
        <>
          {t('dashboard.prepost.change')} <b className={styles.num}>+{c.change}</b> {t('dashboard.pts')} ·{' '}
          {t('dashboard.sample')}
        </>
      }
    />,
  );
  return (
    <g
      className={styles.grp}
      tabIndex={0}
      role="img"
      aria-label={t('dashboard.prepost.cohortLabel', { c: c.cohort, pre: c.pre, post: c.post, d: c.change })}
      {...tip}
    >
      <rect className={styles.hit} x={L + gw * i + 2} y={Tp - 14} width={gw - 4} height={ih + 14} rx={10} />
      <path
        className={styles.bar}
        style={{ ['--i' as string]: i }}
        d={barPath(cx - bw - 1.5, y(c.pre), bw, (c.pre / 100) * ih, 4)}
        fill="#F5C36A"
        stroke="rgba(23,33,61,.22)"
        strokeWidth={1}
      />
      <path
        className={styles.bar}
        style={{ ['--i' as string]: i }}
        d={barPath(cx + 1.5, y(c.post), bw, (c.post / 100) * ih, 4)}
        fill="url(#qd-post)"
      />
      <text
        x={cx}
        y={y(c.post) - 8}
        textAnchor="middle"
        fontSize={11.5}
        fontWeight={700}
        fill="var(--color-text)"
      >
        +{c.change}
      </text>
      <text x={cx} y={H - 10} textAnchor="middle" fontSize={12} fontWeight={600} fill="var(--color-muted)">
        {gw > 76 ? `${t('dashboard.cohort')} ` : ''}
        {c.cohort}
      </text>
    </g>
  );
}

/** Paired columns: pre (light, outlined) and post (gradient) per cohort. Axes and labels stay LTR in both languages. */
function ColumnPairChart({ cohorts }: { cohorts: CohortPoint[] }) {
  const { t } = useTranslation();
  const [ref, measured] = useElementWidth<HTMLDivElement>();
  const w = Math.max(260, measured || 560);
  const H = w < 420 ? 240 : w > 640 ? 280 : 260;
  const L = 34;
  const R = 4;
  const Tp = 24;
  const B = 32;
  const iw = w - L - R;
  const ih = H - Tp - B;
  const gw = iw / cohorts.length;
  const bw = Math.min(32, Math.max(9, gw * 0.26));
  const y = (v: number) => Tp + ih - (v / 100) * ih;
  const gradId = 'qd-post';
  return (
    <div ref={ref} className={styles.chart} dir="ltr">
      <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} role="img" aria-label={t('dashboard.prepost.alt')}>
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--color-grad-a)" />
            <stop offset="1" stopColor="var(--color-grad-b)" />
          </linearGradient>
        </defs>
        {[0, 25, 50, 75, 100].map((v) => (
          <g key={v}>
            <line
              x1={L}
              x2={w - R}
              y1={y(v)}
              y2={y(v)}
              stroke={
                v
                  ? 'color-mix(in srgb, var(--color-support-1) 80%, transparent)'
                  : 'color-mix(in srgb, var(--color-grad-a) 40%, transparent)'
              }
              strokeWidth={1}
            />
            <text
              x={L - 8}
              y={y(v) + 4}
              textAnchor="end"
              fontSize={11}
              fontWeight={500}
              fill="var(--color-muted)"
            >
              {v}
            </text>
          </g>
        ))}
        {cohorts.map((c, i) => (
          <CohortGroup key={c.cohort} c={c} i={i} geom={{ L, Tp, ih, gw, bw, H }} y={y} />
        ))}
      </svg>
    </div>
  );
}

function DataTable({ cohorts }: { cohorts: CohortPoint[] }) {
  const { t } = useTranslation();
  return (
    <div className={styles.tableWrap} tabIndex={0} role="region" aria-label={t('dashboard.prepost.title')}>
      <table className={styles.tbl}>
        <caption className={styles.srOnly}>{t('dashboard.prepost.title')}</caption>
        <thead>
          <tr>
            <th scope="col">{t('dashboard.cohort')}</th>
            <th scope="col">{t('dashboard.prepost.pre')}</th>
            <th scope="col">{t('dashboard.prepost.post')}</th>
            <th scope="col">{t('dashboard.prepost.change')}</th>
          </tr>
        </thead>
        <tbody>
          {cohorts.map((c) => (
            <tr key={c.cohort}>
              <th scope="row">{c.cohort}</th>
              <td>
                <span className={styles.num}>{c.pre}</span>
              </td>
              <td>
                <span className={styles.num}>{c.post}</span>
              </td>
              <td>
                <b className={styles.num}>+{c.change}</b>{' '}
                <span className={styles.unit}>{t('dashboard.pts')}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PrePostCard({
  cohorts,
  status,
  onReset,
}: {
  cohorts: CohortPoint[];
  status: DashboardStatus;
  onReset: () => void;
}) {
  const { t } = useTranslation();
  const [view, setView] = useState<View>('chart');
  const titleId = useId();
  return (
    <section className={`${styles.card} ${styles.pp}`} aria-labelledby={titleId}>
      <div className={styles.ch}>
        <div>
          <h2 id={titleId}>{t('dashboard.prepost.title')}</h2>
          <p className={styles.sub}>{t('dashboard.prepost.subtitle')}</p>
        </div>
        <div className={`${styles.seg} ${styles.mini}`} role="group" aria-label={t('dashboard.prepost.view')}>
          {(['chart', 'table'] as const).map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
              {t(`dashboard.prepost.${v}`)}
            </button>
          ))}
        </div>
      </div>
      {status === 'loading' ? (
        <div className={styles.sk} style={{ blockSize: 250, borderRadius: 16 }} aria-hidden="true" />
      ) : status === 'empty' ? (
        <CardEmpty onReset={onReset} />
      ) : view === 'table' ? (
        <DataTable cohorts={cohorts} />
      ) : (
        <>
          <div className={styles.legend}>
            <span>
              <i className={`${styles.sw} ${styles.pre}`} />
              {t('dashboard.prepost.pre')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.post}`} />
              {t('dashboard.prepost.post')}
            </span>
            <span className={styles.legendEnd}>
              <b className={styles.num}>+Δ</b> = {t('dashboard.prepost.legendChange')}
            </span>
          </div>
          <ColumnPairChart cohorts={cohorts} />
        </>
      )}
      <p className={styles.fn}>
        <Icon name="info" size={15} />
        <span>{t('dashboard.prepost.footnote')}</span>
      </p>
    </section>
  );
}
