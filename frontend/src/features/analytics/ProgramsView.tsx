import { useState } from 'react';
import { TIcon } from '../training/icons';
import { StatusBadge } from '../training/ui';
import { PrePostTable, usePrePostGroup } from './charts';
import { MAX_PROGRAMS, MIN_PAIRS, MIN_PROGRAMS, aggregate, sampleState, type Aggregate } from './metrics';
import {
  ChartCard,
  ColumnChart,
  DataTable,
  Delta,
  HRow,
  LegendPP,
  Num,
  SampleBadge,
  Source,
  pcent,
  show,
  fmt1,
  styles,
  tstyles,
  useAn,
  useAnNames,
} from './ui';
import type { AnalyticsViewProps } from './types';
import { useShell } from '../../components/shell/ShellContext';

const DEFAULT_SELECTION = ['PRG-01', 'PRG-02', 'PRG-03'];

export function ProgramsView({ data, es, forceInsufficient }: AnalyticsViewProps) {
  const t = useAn();
  const nm = useAnNames(data);
  const ppGroup = usePrePostGroup();
  const { notify } = useShell();
  const [sel, setSel] = useState<string[]>(DEFAULT_SELECTION);

  const toggle = (id: string) => {
    if (sel.includes(id)) {
      if (sel.length <= MIN_PROGRAMS) return notify(t('pc_min'));
      setSel(sel.filter((x) => x !== id));
    } else {
      if (sel.length >= MAX_PROGRAMS) return notify(t('pc_max'));
      setSel(data.programs.map((p) => p.id).filter((x) => x === id || sel.includes(x)));
    }
  };

  const groups = sel.map((id) => {
    const rows = es.filter((e) => e.programId === id);
    return { id, program: data.programs.find((p) => p.id === id)!, rows, agg: aggregate(rows) as Aggregate };
  });
  const withData = groups.filter((g) => g.rows.length > 0);
  const chosen = es.filter((e) => sel.includes(e.programId));
  const insufficient = forceInsufficient || aggregate(chosen).pairs < MIN_PAIRS;

  return (
    <div className={styles.wrap}>
      <section className={`${tstyles.card} ${styles.card2}`} aria-labelledby="an-pc-t">
        <div className={styles.ct}>
          <div>
            <h2 id="an-pc-t">{t('pc_t')}</h2>
            <p>{t('pc_s')}</p>
          </div>
          <span className={styles.nb} role="status">
            {t('pc_cnt', { count: sel.length })}
          </span>
        </div>
        <div className={styles.pick} role="group" aria-label={t('pc_t')}>
          {data.programs.map((p) => {
            const on = sel.includes(p.id);
            return (
              <button
                key={p.id}
                type="button"
                className={styles.pc}
                aria-pressed={on}
                onClick={() => toggle(p.id)}
              >
                <span className={styles.ck} aria-hidden="true" />
                {nm.program(p.id)}{' '}
                <small>
                  <Num>{es.filter((e) => e.programId === p.id).length}</Num>
                </small>
              </button>
            );
          })}
        </div>
      </section>

      <div className={styles.cmp}>
        {groups.map((g) => {
          const a = g.agg;
          const name = nm.program(g.id);
          return (
            <article key={g.id} className={`${tstyles.card} ${styles.cp}`} aria-label={name}>
              <div className={styles.hd}>
                <span className={styles.ic}>
                  <TIcon name="programs" />
                </span>
                <div>
                  <h3>{name}</h3>
                  <StatusBadge st={g.program.status} />
                </div>
              </div>
              {g.rows.length === 0 ? (
                <>
                  <div className={`${styles.tr} ${styles.na}`} style={{ blockSize: 46, borderRadius: 12 }} />
                  <div className={styles.row}>
                    <span>{t('pc_nodata')}</span>
                  </div>
                </>
              ) : (
                <>
                  <div className={styles.big}>
                    <div
                      className={styles.sc}
                      aria-label={`${t('pc_cmp')}: ${a.pairs ? show(a.preAvg) : '—'} → ${a.pairs ? show(a.postAvg) : '—'}`}
                    >
                      <span className={styles.p}>
                        <Num>{a.pairs ? show(a.preAvg) : '—'}</Num>
                      </span>
                      <TIcon name="arrow" />
                      <span className={styles.q}>
                        <Num>{a.pairs ? show(a.postAvg) : '—'}</Num>
                      </span>
                    </div>
                    <Delta v={a.pairs ? a.change : null} />
                  </div>
                  <div className={styles.row}>
                    <span>{t('pc_cmp')}</span>
                    <SampleBadge pairs={a.pairs} />
                  </div>
                  <HRow
                    name={t('pc_pr')}
                    width={a.pairedCoverage ?? 0}
                    tone="cv"
                    value={
                      <b>
                        <Num>{pcent(a.pairedCoverage)}</Num>
                      </b>
                    }
                    aria={`${t('pc_pr')}: ${pcent(a.pairedCoverage)}`}
                  />
                  <HRow
                    name={t('pc_pg')}
                    width={Math.round(a.progressAvg ?? 0)}
                    value={
                      <b>
                        <Num>{Math.round(a.progressAvg ?? 0)}%</Num>
                      </b>
                    }
                    aria={`${t('pc_pg')}: ${Math.round(a.progressAvg ?? 0)}%`}
                  />
                  <div className={styles.row}>
                    <span>{t('pc_enr')}</span>
                    <b>
                      <Num>{a.n}</Num>
                    </b>
                  </div>
                  <div className={styles.row}>
                    <span>{t('pc_dn')}</span>
                    <b>
                      <Num>{`${a.finished}/${a.n}`}</Num>
                    </b>
                  </div>
                  {sampleState(a.pairs) !== 'ok' ? (
                    <div className={styles.warn}>
                      <TIcon name="warn" />
                      <span>{a.pairs === 0 ? t('np0') : t('lowT', { min: MIN_PAIRS })}</span>
                    </div>
                  ) : null}
                </>
              )}
            </article>
          );
        })}
      </div>

      <div className={styles.g2}>
        {insufficient ? (
          <section className={`${tstyles.card} ${styles.card2}`} aria-label={t('pc_ch')}>
            <div className={styles.ct}>
              <div>
                <h2>{t('pc_ch')}</h2>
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
        ) : (
          <ChartCard
            title={t('pc_ch')}
            sub={t('pc_ch_s')}
            legend={<LegendPP missing small />}
            chart={
              <ColumnChart
                label={t('pc_ch')}
                groups={withData.map((g) => ppGroup(g.id, nm.program(g.id), g.agg))}
              />
            }
            table={
              <PrePostTable
                caption={t('pc_ch')}
                firstHead={t('th_prog')}
                groups={withData.map((g) => ({ id: g.id, name: nm.program(g.id), agg: g.agg }))}
              />
            }
            foot={<Source>{t('nc')}</Source>}
          />
        )}

        <ChartCard
          title={t('pc_ci')}
          sub={t('pc_ci_s')}
          legend={
            <div className={styles.lg}>
              <span className={styles.cov}>
                <i />
                {t('lg_cov')}
              </span>
              <span className={styles.post}>
                <i />
                {t('lg_pg')}
              </span>
            </div>
          }
          chart={
            <div className={styles.hb}>
              {groups.map((g) => {
                const a = g.agg;
                const name = nm.program(g.id);
                if (!g.rows.length)
                  return (
                    <HRow
                      key={g.id}
                      name={name}
                      width={null}
                      value={t('pc_nodata')}
                      aria={`${name}: ${t('pc_nodata')}`}
                    />
                  );
                return (
                  <div
                    key={g.id}
                    className={`${styles.hr} ${styles.pair}`}
                    tabIndex={0}
                    role="group"
                    aria-label={`${name}: ${t('lg_cov')} ${pcent(a.pairedCoverage)}, ${t('lg_pg')} ${Math.round(a.progressAvg ?? 0)}%`}
                  >
                    <div className={styles.t}>
                      <span>{name}</span>
                      <span className={styles.vv}>
                        <SampleBadge pairs={a.pairs} />
                      </span>
                    </div>
                    <div className={`${styles.tr} ${styles.sm}`}>
                      <i
                        className={`${styles.f2} ${styles.cv}`}
                        style={{ ['--w' as string]: `${a.pairedCoverage ?? 0}%` }}
                      />
                    </div>
                    <div className={`${styles.tr} ${styles.sm}`}>
                      <i
                        className={styles.f2}
                        style={{ ['--w' as string]: `${Math.round(a.progressAvg ?? 0)}%` }}
                      />
                    </div>
                    <div className={styles.t}>
                      <span className={styles.vv}>
                        {t('lg_cov')}{' '}
                        <b>
                          <Num>{pcent(a.pairedCoverage)}</Num>
                        </b>{' '}
                        · {t('lg_pg')}{' '}
                        <b>
                          <Num>{Math.round(a.progressAvg ?? 0)}%</Num>
                        </b>
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          }
        />
      </div>

      <section className={`${tstyles.card} ${styles.card2}`} aria-labelledby="an-pct-t">
        <div className={styles.ct}>
          <div>
            <h2 id="an-pct-t">{t('pc_tb')}</h2>
            <p>{t('nc')}</p>
          </div>
        </div>
        <DataTable
          caption={`${t('pc_tb')} — ${t('syn_fx')}`}
          heads={[
            t('th_prog'),
            t('th_st'),
            t('th_n'),
            t('th_prs'),
            t('th_pos'),
            t('th_pairs'),
            t('th_cov'),
            t('th_pre'),
            t('th_post'),
            t('th_chg'),
            t('th_pg'),
            t('th_done'),
          ]}
          numeric={[2, 3, 4, 6, 7, 8, 10, 11]}
          rows={groups.map((g) => {
            const a = g.agg;
            return [
              nm.program(g.id),
              <StatusBadge key="s" st={g.program.status} />,
              <Num key="n">{a.n}</Num>,
              <Num key="wp">{a.withPre}</Num>,
              <Num key="wq">{a.withPost}</Num>,
              <SampleBadge key="p" pairs={a.pairs} />,
              a.pairedCoverage === null ? '—' : <Num key="c">{a.pairedCoverage}%</Num>,
              a.pairs ? <Num key="a">{fmt1(a.preAvg)}</Num> : '—',
              a.pairs ? <Num key="b">{fmt1(a.postAvg)}</Num> : '—',
              <Delta key="d" v={a.pairs ? a.change : null} detail />,
              a.n ? <Num key="g">{Math.round(a.progressAvg ?? 0)}%</Num> : '—',
              a.n ? <Num key="f">{`${a.finished}/${a.n}`}</Num> : '—',
            ];
          })}
        />
      </section>
    </div>
  );
}
