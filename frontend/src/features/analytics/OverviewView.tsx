import { TIcon } from '../training/icons';
import { PrePostTable, usePrePostGroup } from './charts';
import { CHANGE_BINS, MIN_PAIRS, aggregate, byProgram, changeDistribution } from './metrics';
import {
  ChartCard,
  ColumnChart,
  DataTable,
  HRow,
  LegendPP,
  Num,
  Source,
  cssVars,
  pcent,
  signedText,
  styles,
  tstyles,
  useAn,
  useAnNames,
  usePairs,
} from './ui';
import type { AnalyticsViewProps } from './types';

function InsufficientCard({ title }: { title: string }) {
  const t = useAn();
  return (
    <section className={`${tstyles.card} ${styles.card2}`} aria-label={title}>
      <div className={styles.ct}>
        <div>
          <h2>{title}</h2>
        </div>
      </div>
      <div className={tstyles.empty} role="status">
        <span className={tstyles.eic}>
          <TIcon name="info" />
        </span>
        <b>{t('st_i_t')}</b>
        <p>{t('st_i_s', { min: MIN_PAIRS })}</p>
      </div>
      <Source>{t('st_i_n')}</Source>
    </section>
  );
}

export function OverviewView({ data, es, forceInsufficient }: AnalyticsViewProps) {
  const t = useAn();
  const nm = useAnNames(data);
  const pl = usePairs();
  const ppGroup = usePrePostGroup();
  const a = aggregate(es);
  const groups = byProgram(data, es);
  const cohortCount = new Set(es.map((e) => e.cohort)).size;
  const insufficient = forceInsufficient || a.pairs < MIN_PAIRS;

  const kpis: [string, string, string, string, number | null][] = [
    [
      'participants',
      t('k_en'),
      String(a.n),
      t('k_en_s', { p: t('k_prog', { count: groups.length }), c: t('k_cohort', { count: cohortCount }) }),
      null,
    ],
    ['assessments', t('k_pre'), pcent(a.preCoverage), t('k_pre_s', { a: a.withPre, b: a.n }), a.preCoverage],
    ['layers', t('k_pair'), pcent(a.pairedCoverage), t('k_pair_s', { a: a.pairs, b: a.n }), a.pairedCoverage],
    [
      'pulse',
      t('k_chg'),
      a.pairs ? signedText(a.change) : t('k_chg_0'),
      a.pairs
        ? `${t('k_chg_s', { n: a.pairs })}${a.pairs < MIN_PAIRS ? ` · ${t('lg_low')}` : ''}`
        : t('k_chg_s', { n: 0 }),
      null,
    ],
    [
      'target',
      t('k_pg'),
      pcent(a.progressAvg === null ? null : Math.round(a.progressAvg)),
      t('k_pg_s', { n: a.finished }),
      a.progressAvg === null ? null : Math.round(a.progressAvg),
    ],
    ['clock', t('k_aw'), String(a.awaiting), t('k_aw_s'), null],
  ];

  // Coverage donut: pairs / pre only / none (of enrolments in scope).
  const preOnly = a.withPre - a.pairs;
  const none = a.n - a.withPre;
  const C = 2 * Math.PI * 58;
  const parts = [
    { v: a.pairs, stroke: 'var(--color-grad-a)' },
    { v: preOnly, stroke: '#F5C36A' },
    { v: none, stroke: 'url(#an-hatch)' },
  ].map((x) => ({ ...x, len: a.n ? (x.v / a.n) * C : 0 }));
  const segs = parts.map((x, i) => (
    <circle
      key={x.stroke}
      cx="70"
      cy="70"
      r="58"
      stroke={x.stroke}
      strokeDasharray={`${x.len.toFixed(1)} ${(C - x.len).toFixed(1)}`}
      strokeDashoffset={(-parts.slice(0, i).reduce((s, y) => s + y.len, 0)).toFixed(1)}
    />
  ));
  const share = (v: number) => (a.n ? Math.round((v / a.n) * 100) : 0);

  const pp = groups.map((g) => ({ id: g.id, name: nm.program(g.id), agg: g.agg }));
  const bins = changeDistribution(a.changes);
  const binMax = Math.max(4, Math.ceil(Math.max(0, ...bins) / 4) * 4);

  return (
    <div className={styles.wrap}>
      <div className={styles.kp} role="list">
        {kpis.map(([icon, label, value, sub, bar]) => (
          <div key={label} className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
            <span className={tstyles.ki}>
              <TIcon name={icon} />
            </span>
            <div className={styles.kb}>
              <div className={tstyles.kl}>{label}</div>
              <div className={tstyles.kv2}>
                <Num>{value}</Num>
              </div>
              <div className={tstyles.ks2}>{sub}</div>
              {bar === null ? null : (
                <div className={styles.kbar} aria-hidden="true">
                  <i style={cssVars({ '--v': `${bar}%` })} />
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      <div className={styles.g2}>
        {insufficient ? (
          <InsufficientCard title={t('o_pp')} />
        ) : (
          <ChartCard
            title={t('o_pp')}
            sub={t('o_pp_s', { min: MIN_PAIRS })}
            legend={<LegendPP missing small />}
            chart={
              <ColumnChart
                label={t('o_pp')}
                height={250}
                groups={groups.map((g) => ppGroup(g.id, nm.program(g.id), g.agg))}
              />
            }
            table={<PrePostTable caption={t('o_pp')} firstHead={t('th_prog')} groups={pp} />}
            foot={<Source>{t('nc')}</Source>}
          />
        )}

        <ChartCard
          title={t('o_cov')}
          sub={t('o_cov_s')}
          chart={
            <>
              <div className={styles.dn}>
                <div
                  className={styles.ring}
                  role="img"
                  aria-label={`${t('c_cov')} ${pcent(a.pairedCoverage)}`}
                >
                  <svg viewBox="0 0 140 140" aria-hidden="true">
                    <defs>
                      <pattern
                        id="an-hatch"
                        width="7"
                        height="7"
                        patternUnits="userSpaceOnUse"
                        patternTransform="rotate(45)"
                      >
                        <rect width="7" height="7" fill="var(--color-canvas)" />
                        <rect width="3" height="7" fill="var(--color-muted)" opacity=".4" />
                      </pattern>
                    </defs>
                    <circle cx="70" cy="70" r="58" stroke="var(--color-support-2)" />
                    {segs}
                  </svg>
                  <div className={styles.mid}>
                    <b>
                      <Num>{pcent(a.pairedCoverage)}</Num>
                    </b>
                    <small>{t('c_cov')}</small>
                  </div>
                </div>
                <div className={styles.dl}>
                  {(
                    [
                      ['d1', t('c_pair'), a.pairs],
                      ['d2', t('c_pre'), preOnly],
                      ['d3', t('c_none'), none],
                    ] as const
                  ).map(([k, label, v]) => (
                    <div key={k}>
                      <i className={styles[k]} />
                      <span>
                        {label}
                        <small>
                          <Num>{share(v)}%</Num>
                        </small>
                      </span>
                      <b>
                        <Num>{v}</Num>
                      </b>
                    </div>
                  ))}
                </div>
              </div>
              <div className={styles.cvp}>
                <h3>{t('o_cvp')}</h3>
                <div className={styles.hb}>
                  {groups.map((g) => {
                    const c = g.agg.pairedCoverage ?? 0;
                    const name = nm.program(g.id);
                    return (
                      <HRow
                        key={g.id}
                        name={name}
                        width={c}
                        tone="cv"
                        value={
                          <>
                            <b>
                              <Num>{c}%</Num>
                            </b>{' '}
                            · <Num>{`${g.agg.pairs}/${g.agg.n}`}</Num>
                          </>
                        }
                        aria={`${name}: ${t('c_pair')} ${g.agg.pairs}/${g.agg.n}`}
                        tip={{
                          head: name,
                          rows: [
                            [t('c_pair'), `${g.agg.pairs} / ${g.agg.n}`],
                            [t('c_pre'), g.agg.withPre - g.agg.pairs],
                            [t('c_none'), g.agg.n - g.agg.withPre],
                          ],
                          foot: t('syn_n'),
                        }}
                      />
                    );
                  })}
                </div>
              </div>
            </>
          }
          foot={
            <Source>
              {t('k_pre_s', { a: a.withPre, b: a.n })} · {t('syn_fx')}
            </Source>
          }
        />
      </div>

      <div className={styles.g2e}>
        {insufficient ? (
          <InsufficientCard title={t('o_dist')} />
        ) : (
          <ChartCard
            title={t('o_dist')}
            sub={t('o_dist_s')}
            chart={
              <ColumnChart
                label={t('o_dist')}
                height={190}
                max={binMax}
                minGroup={44}
                groups={CHANGE_BINS.map((b, i) => ({
                  key: b.id,
                  label: <bdi dir="ltr">{b.id}</bdi>,
                  series: [{ v: bins[i], tone: i === 0 ? ('neg' as const) : ('gd' as const) }],
                  aria: `${b.id} ${t('pts_other')}: ${bins[i]}`,
                  tip: { head: `${b.id} ${t('pts_other')}`, rows: [[t('th_pairs'), bins[i]]], foot: t('nc') },
                }))}
              />
            }
            table={
              <DataTable
                caption={`${t('o_dist')} — ${t('syn_fx')}`}
                heads={[t('th_bin'), t('th_pairs')]}
                numeric={[1]}
                rows={CHANGE_BINS.map((b, i) => [
                  <bdi key="b" dir="ltr">
                    {b.id}
                  </bdi>,
                  <Num key="n">{bins[i]}</Num>,
                ])}
              />
            }
            foot={
              <Source>
                {pl(a.pairs)} · {t('nc')}
              </Source>
            }
          />
        )}

        <ChartCard
          title={t('o_prg')}
          sub={t('o_prg_s')}
          chart={
            <div className={styles.hb}>
              {groups.map((g) => {
                const pg = Math.round(g.agg.progressAvg ?? 0);
                const name = nm.program(g.id);
                return (
                  <HRow
                    key={g.id}
                    name={name}
                    width={pg}
                    value={
                      <>
                        <b>
                          <Num>{pg}%</Num>
                        </b>{' '}
                        · {t('th_done')} <Num>{`${g.agg.finished}/${g.agg.n}`}</Num>
                      </>
                    }
                    aria={`${name}: ${pg}%`}
                    tip={{
                      head: name,
                      rows: [
                        [t('th_pg'), `${pg}%`],
                        [t('th_n'), g.agg.n],
                        [t('th_done'), g.agg.finished],
                      ],
                      foot: t('syn_n'),
                    }}
                  />
                );
              })}
            </div>
          }
          table={
            <DataTable
              caption={`${t('o_prg')} — ${t('syn_fx')}`}
              heads={[t('th_prog'), t('th_n'), t('th_pg'), t('th_done')]}
              numeric={[1, 2, 3]}
              rows={groups.map((g) => [
                nm.program(g.id),
                <Num key="n">{g.agg.n}</Num>,
                <Num key="p">{Math.round(g.agg.progressAvg ?? 0)}%</Num>,
                <Num key="d">{g.agg.finished}</Num>,
              ])}
            />
          }
        />
      </div>
    </div>
  );
}
