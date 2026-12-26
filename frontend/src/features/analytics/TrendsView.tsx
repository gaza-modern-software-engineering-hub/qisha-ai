import { useState } from 'react';
import type { CohortKey } from '../assessments/types';
import { avg } from '../assessments/model';
import {
  MIN_PAIRS,
  MONTHS,
  SCORE_BINS,
  aggregate,
  byCohort,
  byProgram,
  monthly,
  scoreDistribution,
  type ScopedEnrolment,
} from './metrics';
import {
  ChartCard,
  ColumnChart,
  DataTable,
  Delta,
  LegendPP,
  Num,
  SampleBadge,
  Seg,
  Source,
  cssVars,
  show,
  fmt1,
  styles,
  tipAttr,
  useAn,
  useAnNames,
  useMonthLabel,
} from './ui';
import type { AnalyticsViewProps } from './types';

type Metric = 'count' | 'avg';
type Breakdown = 'program' | 'cohort';

const W = 640;
const H = 240;
const PAD = { l: 38, r: 14, t: 22, b: 34 };

function LineChart({
  months,
  rtl,
  label,
}: {
  months: ReturnType<typeof monthly>;
  rtl: boolean;
  label: string;
}) {
  const t = useAn();
  const { monthLabel, monthYear } = useMonthLabel();
  const iw = W - PAD.l - PAD.r;
  const ih = H - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (iw * ((rtl ? MONTHS.length - 1 - i : i) + 0.5)) / MONTHS.length;
  const y = (v: number) => PAD.t + ih * (1 - (v - 20) / 80);
  const series = (['pre', 'post'] as const).map((key) => {
    const pts: { i: number; a: number; n: number; k: string }[] = [];
    MONTHS.forEach((k, i) => {
      const a = avg(months[k][key]);
      if (a !== null) pts.push({ i, a, n: months[k][key].length, k });
    });
    return { key, pts };
  });
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={label}>
      {[20, 40, 60, 80, 100].map((v) => (
        <g key={v}>
          <line className={styles.grid} x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} />
          <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end">
            {v}
          </text>
        </g>
      ))}
      <line className={styles.axis} x1={PAD.l} x2={W - PAD.r} y1={PAD.t + ih} y2={PAD.t + ih} />
      {MONTHS.map((k, i) => (
        <text key={k} x={x(i)} y={H - 12} textAnchor="middle">
          {monthLabel(k)}
        </text>
      ))}
      {series.map(({ key, pts }) => (
        <g key={key}>
          {pts.slice(1).map((p1, j) => {
            const p0 = pts[j];
            const adjacent = p1.i - p0.i === 1;
            return (
              <line
                key={p1.k}
                x1={x(p0.i)}
                y1={y(p0.a)}
                x2={x(p1.i)}
                y2={y(p1.a)}
                stroke={key === 'pre' ? 'var(--color-text)' : 'var(--color-grad-a)'}
                strokeOpacity={key === 'pre' ? 0.55 : 1}
                strokeWidth={adjacent ? 2.5 : 2}
                strokeDasharray={adjacent ? undefined : '5 5'}
                strokeLinecap="round"
              />
            );
          })}
          {pts.map((p) => {
            const low = p.n < MIN_PAIRS;
            const name = t(key);
            const head = monthYear(p.k);
            return (
              <g
                key={p.k}
                className={styles.pt}
                role="img"
                aria-label={`${monthYear(p.k)} ${name} ${fmt1(p.a)}, ${t('sample_n', { n: p.n })}`}
                data-tt={tipAttr(
                  head,
                  [
                    [name, fmt1(p.a)],
                    [t('n_lbl'), `${p.n}${low ? ` · ${t('lg_low')}` : ''}`],
                  ],
                  low ? t('lowT', { min: MIN_PAIRS }) : t('syn_n'),
                )}
              >
                <circle className={styles.hit} cx={x(p.i)} cy={y(p.a)} r={20} />
                <circle
                  className={styles.mk}
                  cx={x(p.i)}
                  cy={y(p.a)}
                  r={6.5}
                  fill={
                    low ? 'var(--color-surface)' : key === 'pre' ? 'var(--color-pre)' : 'var(--color-grad-a)'
                  }
                  stroke={
                    key === 'pre' ? 'var(--color-text)' : low ? 'var(--color-grad-a)' : 'var(--color-surface)'
                  }
                  strokeWidth={key === 'pre' ? (low ? 2 : 1.5) : 2.5}
                />
                <text className={styles.vt} x={x(p.i)} y={y(p.a) - 12} textAnchor="middle">
                  {show(p.a)}
                </text>
              </g>
            );
          })}
        </g>
      ))}
    </svg>
  );
}

export function TrendsView({ data, es }: AnalyticsViewProps) {
  const t = useAn();
  const nm = useAnNames(data);
  const { monthLabel, monthYear } = useMonthLabel();
  const [metric, setMetric] = useState<Metric>('count');
  const [breakdown, setBreakdown] = useState<Breakdown>('program');
  const rtl = nm.lang === 'ar';

  const m = monthly(es);
  const a = aggregate(es);
  const countMax = Math.max(
    4,
    Math.ceil(Math.max(0, ...MONTHS.flatMap((k) => [m[k].pre.length, m[k].post.length])) / 4) * 4,
  );
  const preBins = scoreDistribution(a.preScores);
  const postBins = scoreDistribution(a.postScores);
  const distMax = Math.max(4, Math.ceil(Math.max(0, ...preBins, ...postBins) / 4) * 4);

  const groups = breakdown === 'program' ? byProgram(data, es) : byCohort(data, es);
  const nameOf = (id: string) => (breakdown === 'program' ? nm.program(id) : nm.cohort(id as CohortKey));
  const X = (v: number) => `${(((v - 20) / 80) * 100).toFixed(1)}%`;

  const countChart = (
    <ColumnChart
      label={t('tr_t')}
      minGroup={32}
      max={countMax}
      groups={MONTHS.map((k) => {
        const p = m[k].pre.length;
        const q = m[k].post.length;
        const none = !p && !q;
        return {
          key: k,
          label: monthLabel(k),
          series: none
            ? [
                { v: null, tone: 'pre' as const },
                { v: null, tone: 'post' as const },
              ]
            : [
                { v: p, tone: 'pre' as const },
                { v: q, tone: 'post' as const },
              ],
          missingText: '—',
          aria: `${monthLabel(k)}: ${t('pre')} ${none ? '—' : p}, ${t('post')} ${none ? '—' : q}`,
          tip: {
            head: monthYear(k),
            rows: [
              [t('pre'), none ? '—' : p],
              [t('post'), none ? '—' : q],
            ],
            foot: t('syn_n'),
          },
        };
      })}
    />
  );

  return (
    <div className={styles.wrap}>
      <div className={styles.g2}>
        <ChartCard
          title={t('tr_t')}
          sub={t('tr_t_s')}
          right={
            <Seg<Metric>
              label={t('tr_m')}
              value={metric}
              onChange={setMetric}
              items={[
                { id: 'count', label: t('tr_c'), icon: 'chart' },
                { id: 'avg', label: t('tr_a'), icon: 'trend' },
              ]}
            />
          }
          legend={<LegendPP />}
          chart={
            metric === 'count' ? (
              countChart
            ) : (
              <>
                <div
                  className={styles.ln2}
                  tabIndex={0}
                  role="region"
                  aria-label={`${t('tr_t')} · ${t('kb_scroll')}`}
                >
                  <LineChart months={m} rtl={rtl} label={t('tr_t')} />
                </div>
                <Source>{t('tr_gap')}</Source>
              </>
            )
          }
          table={
            <DataTable
              caption={`${t('tr_t')} — ${t('syn_fx')}`}
              heads={[t('th_mo'), t('th_prs'), t('th_pre'), t('th_pos'), t('th_post')]}
              numeric={[1, 2, 3, 4]}
              rows={MONTHS.map((k) => [
                <span key="m">
                  {monthLabel(k)} <small className={styles.nb}>{k}</small>
                </span>,
                <Num key="a">{m[k].pre.length}</Num>,
                m[k].pre.length ? <Num key="b">{fmt1(avg(m[k].pre))}</Num> : '—',
                <Num key="c">{m[k].post.length}</Num>,
                m[k].post.length ? <Num key="d">{fmt1(avg(m[k].post))}</Num> : '—',
              ])}
            />
          }
        />

        <ChartCard
          title={t('tr_d')}
          sub={t('tr_d_s')}
          legend={<LegendPP />}
          chart={
            <ColumnChart
              label={t('tr_d')}
              minGroup={38}
              max={distMax}
              groups={SCORE_BINS.map(([lo, hi], i) => {
                const lb = `${lo}–${hi}`;
                return {
                  key: lb,
                  label: <bdi dir="ltr">{lb}</bdi>,
                  series: [
                    { v: preBins[i], tone: 'pre' as const },
                    { v: postBins[i], tone: 'post' as const },
                  ],
                  aria: `${lb}: ${t('pre')} ${preBins[i]}, ${t('post')} ${postBins[i]}`,
                  tip: {
                    head: lb,
                    rows: [
                      [t('pre'), preBins[i]],
                      [t('post'), postBins[i]],
                    ],
                    foot: t('syn_n'),
                  },
                };
              })}
            />
          }
          table={
            <DataTable
              caption={`${t('tr_d')} — ${t('syn_fx')}`}
              heads={[t('th_bin'), t('th_prs'), t('th_pos')]}
              numeric={[1, 2]}
              rows={SCORE_BINS.map(([lo, hi], i) => [
                <bdi key="b" dir="ltr">{`${lo}–${hi}`}</bdi>,
                <Num key="a">{preBins[i]}</Num>,
                <Num key="c">{postBins[i]}</Num>,
              ])}
            />
          }
          foot={
            <Source>
              {t('rec', { count: a.preScores.length })} ({t('pre')}) ·{' '}
              {t('rec', { count: a.postScores.length })} ({t('post')}). {t('nc')}
            </Source>
          }
        />
      </div>

      <ChartCard
        title={t('tr_b')}
        sub={t('tr_b_s')}
        right={
          <Seg<Breakdown>
            label={t('by_l')}
            value={breakdown}
            onChange={setBreakdown}
            items={[
              { id: 'program', label: t('by_prog') },
              { id: 'cohort', label: t('by_coh') },
            ]}
          />
        }
        chart={
          <DataTable
            caption={`${t('tr_b')} — ${t('syn_fx')}`}
            heads={[
              t(breakdown === 'program' ? 'th_prog' : 'th_coh'),
              t('th_rec'),
              t('th_pairs'),
              t('th_pre'),
              t('th_post'),
              t('th_chg'),
              t('th_rng'),
              t('th_last'),
            ]}
            numeric={[1, 3, 4]}
            rows={groups.map((g) => {
              const ag = g.agg;
              const last = (g.rows as ScopedEnrolment[]).reduce((s, e) => {
                const d = e.postDate ?? e.preDate ?? '';
                return d > s ? d : s;
              }, '');
              return [
                <span key="n">
                  {nameOf(g.id)}
                  {breakdown === 'cohort' ? (
                    <small>{nm.program(data.cohorts[g.id as CohortKey].programId)}</small>
                  ) : null}
                </span>,
                <Num key="r">{ag.withPre + ag.withPost}</Num>,
                <SampleBadge key="p" pairs={ag.pairs} />,
                ag.pairs ? <Num key="a">{fmt1(ag.preAvg)}</Num> : '—',
                ag.pairs ? <Num key="b">{fmt1(ag.postAvg)}</Num> : '—',
                <Delta key="d" v={ag.pairs ? ag.change : null} detail />,
                ag.pairs ? (
                  <div
                    key="m"
                    className={styles.mini}
                    role="img"
                    aria-label={`${fmt1(ag.preAvg)} → ${fmt1(ag.postAvg)}`}
                  >
                    <i
                      className={styles.ln}
                      style={cssVars({
                        insetInlineStart: X(Math.min(ag.preAvg as number, ag.postAvg as number)),
                        inlineSize: X(Math.abs((ag.postAvg as number) - (ag.preAvg as number)) + 20),
                      })}
                    />
                    <i
                      className={`${styles.dt} ${styles.pre}`}
                      style={{ insetInlineStart: X(ag.preAvg as number) }}
                    />
                    <i
                      className={`${styles.dt} ${styles.post}`}
                      style={{ insetInlineStart: X(ag.postAvg as number) }}
                    />
                  </div>
                ) : (
                  <div key="m" className={`${styles.mini} ${styles.none}`} aria-label={t('np0')} role="img" />
                ),
                last ? <Num key="l">{last}</Num> : '—',
              ];
            })}
          />
        }
        foot={
          <Source>
            {t('nc')} {t('lowT', { min: MIN_PAIRS })}
          </Source>
        }
      />
    </div>
  );
}
