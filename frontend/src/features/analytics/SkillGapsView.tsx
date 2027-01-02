import { useId, useState } from 'react';
import { fmt, heatColor } from '../assessments/model';
import type { CohortKey, SkillKey } from '../assessments/types';
import { TIcon } from '../training/icons';
import {
  DEFAULT_REFERENCE,
  MIN_PAIRS,
  REFERENCE_RANGE,
  byCohort,
  heatBounds,
  skillLevel,
  type SkillLevel,
} from './metrics';
import {
  ChartCard,
  ColumnChart,
  DataTable,
  HRow,
  LegendPP,
  Num,
  Seg,
  Source,
  cssVars,
  show,
  fmt1,
  styles,
  tstyles,
  useAn,
  useAnNames,
} from './ui';
import type { AnalyticsViewProps } from './types';

type Basis = 'pre' | 'post';
type Display = 'level' | 'gap';

type Cell = { kind: 'na' } | { kind: 'nd' } | { kind: 'value'; stat: SkillLevel; v: number };

export function SkillGapsView({ data, es, filters }: AnalyticsViewProps) {
  const t = useAn();
  const nm = useAnNames(data);
  const refId = useId();
  const [reference, setReference] = useState(DEFAULT_REFERENCE);
  const [basis, setBasis] = useState<Basis>('post');
  const [display, setDisplay] = useState<Display>('level');
  const [cell, setCell] = useState<string | null>('E|empathy');

  const keys = (filters.skill ? [filters.skill] : Object.keys(data.skills)) as SkillKey[];
  const stats = keys.map((k) => ({ k, s: skillLevel(es, k, basis, reference) }));
  const ranked = stats
    .slice()
    .sort((a, b) =>
      a.s.gap === null ? (b.s.gap === null ? 0 : 1) : b.s.gap === null ? -1 : b.s.gap - a.s.gap,
    );

  /* ---- cohort × skill ---- */
  const cohorts = byCohort(data, es);
  const cells = new Map<string, Cell>();
  const shown: number[] = [];
  for (const c of cohorts)
    for (const k of keys) {
      const program = data.programs.find((p) => p.id === data.cohorts[c.id as CohortKey].programId);
      if (!program?.skills.includes(k)) {
        cells.set(`${c.id}|${k}`, { kind: 'na' });
        continue;
      }
      const stat = skillLevel(c.rows, k, basis, reference);
      if (stat.level === null) {
        cells.set(`${c.id}|${k}`, { kind: 'nd' });
        continue;
      }
      const v = display === 'gap' ? reference - stat.level : stat.level;
      shown.push(v);
      cells.set(`${c.id}|${k}`, { kind: 'value', stat, v });
    }
  const bounds =
    display === 'gap' || !shown.length
      ? heatBounds(shown)
      : { min: Math.min(...shown), max: Math.max(...shown) };
  const selected = cell ? cells.get(cell) : undefined;
  const selParts = cell?.split('|') ?? [];

  const lvLabel = basis === 'pre' ? t('pre_s') : t('post_s');
  const rankRows = (
    <div className={styles.hb}>
      {ranked.map((x, i) => {
        const name = nm.skill(x.k);
        const s = x.s;
        return (
          <div key={x.k} className={styles.rk}>
            <span className={`${styles.no} ${s.gap === null ? styles.dim : ''}`}>
              <Num>{i + 1}</Num>
            </span>
            {s.level === null ? (
              <HRow name={name} width={null} value={t('sg_nod')} aria={`${name}: ${t('sg_nod')}`} />
            ) : (
              <HRow
                name={name}
                badge={
                  <span className={styles.nb}>
                    <Num>{t('sample_n', { n: s.n })}</Num>
                  </span>
                }
                width={Math.round(s.level)}
                reference={reference}
                value={
                  <>
                    <b>
                      <Num>{show(s.level)}</Num>
                    </b>{' '}
                    · {fmt(s.gap as number) > 0 ? t('sg_gapn', { v: show(s.gap) }) : t('sg_met')}
                  </>
                }
                aria={`${name}: ${t('th_cur')} ${fmt1(s.level)}, ${fmt(s.gap as number) > 0 ? t('sg_gapn', { v: fmt1(s.gap) }) : t('sg_met')}, ${t('sample_n', { n: s.n })}`}
                tip={{
                  head: name,
                  rows: [
                    [t('th_cur'), fmt1(s.level)],
                    [t('sg_ref'), reference],
                    [t('th_gap'), fmt1(Math.max(0, s.gap as number))],
                    [t('n_lbl'), s.n],
                  ],
                  foot: t('sg_note'),
                }}
              />
            )}
          </div>
        );
      })}
    </div>
  );

  return (
    <div className={styles.wrap}>
      <section className={`${tstyles.card} ${styles.card2}`} aria-labelledby="an-ref-t">
        <div className={styles.ct}>
          <div>
            <h2 id="an-ref-t">{t('sg_ref')}</h2>
            <p>{t('sg_ref_n')}</p>
          </div>
        </div>
        <div className={styles.ref}>
          <label className={styles.lb} htmlFor={refId}>
            {t('sg_ref')}
          </label>
          <input
            id={refId}
            type="range"
            min={REFERENCE_RANGE.min}
            max={REFERENCE_RANGE.max}
            step={1}
            value={reference}
            aria-valuetext={t('ref_val', { v: reference })}
            onChange={(e) => setReference(Number(e.target.value))}
          />
          <output htmlFor={refId}>{reference}</output>
          <Seg<Basis>
            label={t('sg_basis')}
            value={basis}
            onChange={setBasis}
            items={[
              { id: 'pre', label: t('pre_s') },
              { id: 'post', label: t('post_s') },
            ]}
          />
          <Seg<Display>
            label={t('sg_show')}
            value={display}
            onChange={setDisplay}
            items={[
              { id: 'level', label: t('sg_lv') },
              { id: 'gap', label: t('sg_gp') },
            ]}
          />
        </div>
      </section>

      <ChartCard
        title={t('sg_rank')}
        sub={t('sg_rank_s')}
        legend={
          <div className={styles.lg}>
            <span className={styles.post}>
              <i />
              {basis === 'pre' ? t('pre') : t('post')}
            </span>
            <span className={styles.ref2}>
              <i />
              {t('sg_ref')}
            </span>
            <span className={styles.na}>
              <i />
              {t('sg_nod')}
            </span>
          </div>
        }
        chart={rankRows}
        table={
          <DataTable
            caption={t('sg_rank')}
            heads={[t('th_sk'), t('th_cur'), t('th_gap'), t('n_lbl')]}
            numeric={[1, 2, 3]}
            rows={ranked.map((x) => [
              nm.skill(x.k),
              x.s.level === null ? '—' : <Num key="l">{fmt1(x.s.level)}</Num>,
              x.s.gap === null ? '—' : <Num key="g">{fmt1(Math.max(0, x.s.gap as number))}</Num>,
              <Num key="n">{x.s.n}</Num>,
            ])}
          />
        }
        foot={<Source>{t('sg_note')}</Source>}
      />

      <ChartCard
        title={t('sg_cmp')}
        sub={t('sg_cmp_s')}
        legend={<LegendPP />}
        chart={
          <ColumnChart
            label={t('sg_cmp')}
            minGroup={50}
            reference={{ at: reference, label: t('sg_ref') }}
            groups={stats.map(({ k, s }) => {
              const name = nm.skill(k);
              const none = s.nPre === 0 && s.nPost === 0;
              return {
                key: k,
                label: name,
                sub: `${t('sample_n', { n: s.nPre })} / ${s.nPost}`,
                series: none
                  ? [
                      { v: null, tone: 'pre' as const },
                      { v: null, tone: 'post' as const },
                    ]
                  : [
                      { v: s.pre, tone: 'pre' as const },
                      { v: s.post, tone: 'post' as const },
                    ],
                missingText: t('sg_nod'),
                aria: `${name}: ${t('pre')} ${fmt1(s.pre)} (${t('sample_n', { n: s.nPre })}), ${t('post')} ${fmt1(s.post)} (${t('sample_n', { n: s.nPost })})`,
                tip: {
                  head: name,
                  rows: [
                    [t('pre'), `${fmt1(s.pre)} (${t('sample_n', { n: s.nPre })})`],
                    [t('post'), `${fmt1(s.post)} (${t('sample_n', { n: s.nPost })})`],
                    [t('sg_ref'), reference],
                  ],
                  foot: t('sg_note'),
                },
              };
            })}
          />
        }
        table={
          <DataTable
            caption={t('sg_cmp')}
            heads={[t('th_sk'), t('th_pre'), t('th_post')]}
            numeric={[1, 2]}
            rows={stats.map(({ k, s }) => [
              nm.skill(k),
              s.nPre ? (
                <span key="a">
                  <Num>{fmt1(s.pre)}</Num> <small>{t('sample_n', { n: s.nPre })}</small>
                </span>
              ) : (
                '—'
              ),
              s.nPost ? (
                <span key="b">
                  <Num>{fmt1(s.post)}</Num> <small>{t('sample_n', { n: s.nPost })}</small>
                </span>
              ) : (
                '—'
              ),
            ])}
          />
        }
        foot={<Source>{t('sg_note')}</Source>}
      />

      <div className={styles.skg}>
        <ChartCard
          title={t('sg_hm')}
          sub={t('sg_hm_s')}
          chart={
            <>
              <div
                className={styles.hmw}
                tabIndex={0}
                role="region"
                aria-label={`${t('sg_hm')} · ${t('kb_scroll')}`}
              >
                <table className={styles.hm}>
                  <caption className={styles.sr}>{t('sg_hm')}</caption>
                  <thead>
                    <tr>
                      <th scope="col">
                        <span className={styles.sr}>{t('th_coh')}</span>
                      </th>
                      {keys.map((k) => (
                        <th key={k} scope="col">
                          {nm.skill(k)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {cohorts.map((c) => (
                      <tr key={c.id}>
                        <th scope="row">
                          {nm.cohort(c.id as CohortKey)}
                          <small>{nm.program(data.cohorts[c.id as CohortKey].programId)}</small>
                        </th>
                        {keys.map((k) => {
                          const key = `${c.id}|${k}`;
                          const x = cells.get(key) as Cell;
                          const name = `${nm.cohort(c.id as CohortKey)} × ${nm.skill(k)}`;
                          const on = cell === key;
                          if (x.kind === 'na' || x.kind === 'nd')
                            return (
                              <td key={k}>
                                <button
                                  type="button"
                                  className={x.kind === 'na' ? styles.na2 : styles.na}
                                  aria-pressed={on}
                                  aria-label={`${name}: ${x.kind === 'na' ? t('hm_na') : t('hm_nd')}`}
                                  onClick={() => setCell(on ? null : key)}
                                >
                                  {x.kind === 'na' ? t('na_s') : '—'}
                                </button>
                              </td>
                            );
                          const low = x.stat.n < MIN_PAIRS;
                          const met = display === 'gap' && fmt(x.v) <= 0;
                          return (
                            <td key={k}>
                              <button
                                type="button"
                                className={`${met ? styles.neg : ''} ${low ? styles.lo : ''}`}
                                style={
                                  met
                                    ? undefined
                                    : cssVars({ '--hc': heatColor(x.v, bounds.min, bounds.max) })
                                }
                                aria-pressed={on}
                                aria-label={`${name}: ${display === 'gap' ? t('th_gap') : t('th_cur')} ${fmt1(x.v)}, ${t('sample_n', { n: x.stat.n })}${low ? `, ${t('lg_low')}` : ''}`}
                                onClick={() => setCell(on ? null : key)}
                              >
                                {met ? (
                                  <>
                                    <TIcon name="check" />
                                    <small>{t('sg_met')}</small>
                                  </>
                                ) : (
                                  <>
                                    <Num>{show(x.v)}</Num>
                                    <small>
                                      <Num>{t('sample_n', { n: x.stat.n })}</Num>
                                    </small>
                                  </>
                                )}
                              </button>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className={styles.scale}>
                <span>{display === 'gap' ? t('th_gap') : t('th_cur')}:</span>
                <span className={styles.gl}>
                  {bounds.min === null || !isFinite(bounds.min) ? '—' : show(bounds.min)}
                </span>
                <span className={styles.bar} aria-hidden="true" />
                <span className={styles.gl}>
                  {bounds.max === null || !isFinite(bounds.max) ? '—' : show(bounds.max)}
                </span>
                <span>
                  <i className={`${styles.sw} ${styles.neg}`} />
                  {t('hm_ok')}
                </span>
                <span>
                  <i className={`${styles.sw} ${styles.na2}`} />
                  {t('hm_na')}
                </span>
                <span>
                  <i className={`${styles.sw} ${styles.na}`} />
                  {t('hm_nd')}
                </span>
                <span>
                  <i className={`${styles.sw} ${styles.lo}`} />
                  {t('hm_lo')}
                </span>
              </div>
            </>
          }
          table={
            <DataTable
              caption={t('sg_hm')}
              heads={[t('th_coh'), ...keys.map((k) => nm.skill(k))]}
              rows={cohorts.map((c) => [
                nm.cohort(c.id as CohortKey),
                ...keys.map((k) => {
                  const x = cells.get(`${c.id}|${k}`) as Cell;
                  return x.kind === 'na' ? (
                    t('hm_na')
                  ) : x.kind === 'nd' ? (
                    '—'
                  ) : (
                    <span key={k}>
                      <Num>{fmt1(x.v)}</Num> <small>{t('sample_n', { n: x.stat.n })}</small>
                    </span>
                  );
                }),
              ])}
            />
          }
          foot={<Source>{t('sg_note')}</Source>}
        />

        <section className={`${tstyles.card} ${styles.dtl}`} aria-labelledby="an-dt-t">
          <div className={styles.ct}>
            <div>
              <h2 id="an-dt-t">{t('sg_dt')}</h2>
            </div>
          </div>
          <div role="status">
            {!cell || !selected ? (
              <p className={styles.src} style={{ margin: 0 }}>
                {t('sg_dt0')}
              </p>
            ) : (
              <>
                <dl>
                  <div>
                    <dt>{t('dt_c')}</dt>
                    <dd>{nm.cohort(selParts[0] as CohortKey)}</dd>
                  </div>
                  <div>
                    <dt>{t('dt_pg')}</dt>
                    <dd>{nm.program(data.cohorts[selParts[0] as CohortKey].programId)}</dd>
                  </div>
                  <div>
                    <dt>{t('dt_s')}</dt>
                    <dd>{nm.skill(selParts[1] as SkillKey)}</dd>
                  </div>
                  {selected.kind === 'value' ? (
                    <>
                      <div>
                        <dt>{t('dt_n')}</dt>
                        <dd>
                          <Num>{selected.stat.n}</Num>
                        </dd>
                      </div>
                      <div>
                        <dt>{t('dt_pre')}</dt>
                        <dd>
                          <Num>{fmt1(selected.stat.pre)}</Num>{' '}
                          <small>{t('sample_n', { n: selected.stat.nPre })}</small>
                        </dd>
                      </div>
                      <div>
                        <dt>{t('dt_post')}</dt>
                        <dd>
                          <Num>{fmt1(selected.stat.post)}</Num>{' '}
                          <small>{t('sample_n', { n: selected.stat.nPost })}</small>
                        </dd>
                      </div>
                      <div>
                        <dt>{t('dt_lv')}</dt>
                        <dd>
                          <Num>{fmt1(selected.stat.level)}</Num> ({lvLabel})
                        </dd>
                      </div>
                      <div>
                        <dt>{t('dt_gp')}</dt>
                        <dd>
                          {(selected.stat.gap as number) > 0 ? (
                            <Num>{fmt1(selected.stat.gap)}</Num>
                          ) : (
                            <>
                              <Num>{fmt1(0)}</Num> · {t('sg_met')}
                            </>
                          )}
                        </dd>
                      </div>
                    </>
                  ) : (
                    <div>
                      <dt>{selected.kind === 'na' ? t('hm_na') : t('hm_nd')}</dt>
                      <dd>—</dd>
                    </div>
                  )}
                </dl>
                {selected.kind === 'value' && selected.stat.n < MIN_PAIRS ? (
                  <div className={`${tstyles.note} ${tstyles.bl}`}>
                    <TIcon name="warn" />
                    <div>
                      {t('hm_lo')}. {t('lowT', { min: MIN_PAIRS })}
                    </div>
                  </div>
                ) : null}
              </>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
