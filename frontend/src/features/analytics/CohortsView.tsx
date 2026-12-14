import { Fragment, useState } from 'react';
import { useShell } from '../../components/shell/ShellContext';
import type { CohortKey } from '../assessments/types';
import { fmt, heatColor } from '../assessments/model';
import { TIcon } from '../training/icons';
import { MAX_COHORTS, MIN_PAIRS, byCohort, byProgram, heatBounds, type Aggregate } from './metrics';
import {
  ChartCard,
  DataTable,
  Delta,
  Num,
  SampleBadge,
  Seg,
  Source,
  cssVars,
  pcent,
  show,
  signedText,
  styles,
  tipAttr,
  tstyles,
  useAn,
  useAnNames,
} from './ui';
import type { AnalyticsViewProps } from './types';

type SortKey = 'name' | 'n' | 'pairs' | 'cov' | 'pre' | 'post' | 'chg' | 'prog';
type Scope = 'across' | 'within';

const sortValue = (id: string, a: Aggregate, k: SortKey): string | number | null =>
  ({
    name: id,
    n: a.n,
    pairs: a.pairs,
    cov: a.pairedCoverage,
    pre: a.pairs ? a.preAvg : null,
    post: a.pairs ? a.postAvg : null,
    chg: a.pairs ? a.change : null,
    prog: a.progressAvg,
  })[k];

export function CohortsView({ data, es }: AnalyticsViewProps) {
  const t = useAn();
  const nm = useAnNames(data);
  const { notify } = useShell();
  const [scope, setScope] = useState<Scope>('across');
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: 'chg', dir: -1 });
  const [picked, setPicked] = useState<CohortKey[]>(['C', 'E']);

  const cohorts = byCohort(data, es);
  const programs = byProgram(data, es);
  const programOf = (c: string) => data.cohorts[c as CohortKey].programId;

  const sorted = <T extends { id: string; agg: Aggregate }>(rows: T[]) =>
    rows.slice().sort((x, y) => {
      const a = sortValue(x.id, x.agg, sort.key);
      const b = sortValue(y.id, y.agg, sort.key);
      if (a === null || a === undefined) return b === null || b === undefined ? 0 : 1;
      if (b === null || b === undefined) return -1;
      if (a === b) return 0;
      return (a < b ? -1 : 1) * -sort.dir;
    });

  const bounds = heatBounds(cohorts.filter((g) => g.agg.pairs > 0).map((g) => g.agg.change as number));

  const toggle = (c: CohortKey) => {
    if (picked.includes(c)) {
      if (picked.length <= 1) return notify(t('ca_min'));
      setPicked(picked.filter((x) => x !== c));
    } else {
      if (picked.length >= MAX_COHORTS) return notify(t('ca_max'));
      setPicked((Object.keys(data.cohorts) as CohortKey[]).filter((x) => x === c || picked.includes(x)));
    }
  };

  const sortHead = (k: SortKey, label: string) => {
    const on = sort.key === k;
    return (
      <button
        type="button"
        data-on={on}
        aria-label={`${t('sort_by')}: ${label}`}
        onClick={() =>
          setSort(on ? { key: k, dir: -sort.dir as 1 | -1 } : { key: k, dir: k === 'name' ? 1 : -1 })
        }
      >
        {label}
        <TIcon name={on ? (sort.dir < 0 ? 'down' : 'up') : 'sortn'} />
      </button>
    );
  };

  const row = (g: { id: string; agg: Aggregate }, parent: Aggregate | null) => {
    const a = g.agg;
    const c = g.id as CohortKey;
    const on = picked.includes(c);
    const v = a.pairs ? (a.change as number) : null;
    const r = v === null ? null : fmt(v);
    const kind = r === null ? 'na' : r < 0 ? 'neg' : r === 0 ? 'zr' : '';
    const low = a.pairs > 0 && a.pairs < MIN_PAIRS;
    const style =
      kind === '' && v !== null ? cssVars({ '--hc': heatColor(v, bounds.min, bounds.max) }) : undefined;
    const vs = parent && v !== null && parent.pairs ? fmt(v) - fmt(parent.change as number) : null;
    return (
      <tr key={g.id} className={on ? styles.sel : undefined}>
        <th scope="row">
          <div className={styles.rowck}>
            <button
              type="button"
              className={styles.ckb}
              role="checkbox"
              aria-checked={on}
              aria-label={`${t('ca_sel')}: ${nm.cohort(c)}`}
              onClick={() => toggle(c)}
            >
              <span className={styles.ck} aria-hidden="true" />
            </button>
            <div>
              {nm.cohort(c)}
              {scope === 'across' ? <small>{nm.program(programOf(g.id))}</small> : null}
            </div>
          </div>
        </th>
        <td className={styles.nm}>
          <Num>{a.n}</Num>
        </td>
        <td className={styles.nm}>
          <SampleBadge pairs={a.pairs} />
        </td>
        <td className={styles.cvc}>
          <b>
            <Num>{pcent(a.pairedCoverage)}</Num>
          </b>
          <div className={styles.kbar} aria-hidden="true">
            <i style={cssVars({ '--v': `${a.pairedCoverage ?? 0}%` })} />
          </div>
        </td>
        <td className={styles.nm}>{a.pairs ? <Num>{show(a.preAvg)}</Num> : '—'}</td>
        <td className={styles.nm}>{a.pairs ? <Num>{show(a.postAvg)}</Num> : '—'}</td>
        <td className={styles.hmc}>
          <span
            className={`${kind ? styles[kind] : ''} ${low ? styles.lo : ''}`}
            style={style}
            role="img"
            tabIndex={0}
            data-tt={tipAttr(
              nm.cohort(c),
              [
                [t('th_pairs'), a.pairs],
                [t('th_chg'), signedText(v)],
              ],
              low ? t('lowT', { min: MIN_PAIRS }) : t('nc'),
            )}
            aria-label={`${nm.cohort(c)}: ${t('th_chg')} ${signedText(v)}, ${t('th_pairs')} ${a.pairs}`}
          >
            {r === null ? '—' : r < 0 ? <TIcon name="down" /> : r > 0 ? <TIcon name="up" /> : null}
            {r === null ? null : <Num>{signedText(v)}</Num>}
          </span>
        </td>
        {scope === 'within' ? <td>{vs === null ? '—' : <Delta v={vs} />}</td> : null}
        <td className={styles.nm}>
          <Num>{Math.round(a.progressAvg ?? 0)}%</Num>
        </td>
      </tr>
    );
  };

  const heads = [
    <Fragment key="name">{sortHead('name', t('th_coh'))}</Fragment>,
    <Fragment key="n">{sortHead('n', t('th_n'))}</Fragment>,
    <Fragment key="pairs">{sortHead('pairs', t('th_pairs'))}</Fragment>,
    <Fragment key="cov">{sortHead('cov', t('th_cov'))}</Fragment>,
    <Fragment key="pre">{sortHead('pre', t('th_pre'))}</Fragment>,
    <Fragment key="post">{sortHead('post', t('th_post'))}</Fragment>,
    <Fragment key="chg">{sortHead('chg', t('th_chg'))}</Fragment>,
    ...(scope === 'within' ? [t('th_vs')] : []),
    <Fragment key="prog">{sortHead('prog', t('th_pg'))}</Fragment>,
  ];

  const sortedAria = (k: SortKey) => (sort.key === k ? (sort.dir < 0 ? 'descending' : 'ascending') : 'none');

  // Participant strip: one row per synthetic participant reference of each ticked cohort.
  const chosen = cohorts.filter((g) => picked.includes(g.id as CohortKey));
  const X = (v: number) => `${(((v - 20) / 80) * 100).toFixed(1)}%`;
  const ticks = [20, 40, 60, 80, 100];

  const strip = (
    <div className={styles.ds}>
      <div className={styles.lg}>
        <span className={styles.pre}>
          <i />
          {t('pre')}
        </span>
        <span className={styles.post}>
          <i />
          {t('post')}
        </span>
      </div>
      {chosen.map((g) => {
        const c = g.id as CohortKey;
        const all = [...g.agg.preScores, ...g.agg.postScores];
        const range = all.length ? t('ca_rng', { a: Math.min(...all), b: Math.max(...all) }) : t('ca_none');
        return (
          <Fragment key={g.id}>
            <div className={styles.dsh}>
              <b>
                {nm.cohort(c)} <span>· {nm.program(programOf(g.id))}</span>
              </b>
              <span>
                <SampleBadge pairs={g.agg.pairs} /> · {range}
              </span>
            </div>
            {g.rows
              .slice()
              .sort((x, y) => (x.ref < y.ref ? -1 : 1))
              .map((e) => (
                <div
                  key={e.ref + e.programId}
                  className={styles.dr}
                  tabIndex={0}
                  role="img"
                  aria-label={`${e.ref}: ${t('pre')} ${e.pre ?? '—'}, ${t('post')} ${e.post ?? t('ca_nopost')}`}
                  data-tt={tipAttr(
                    e.ref,
                    [
                      [t('pre'), e.pre === null ? '—' : e.pre],
                      [t('post'), e.post === null ? t('ca_nopost') : e.post],
                    ],
                    t('syn_n'),
                  )}
                >
                  <span className={`${styles.rf} ${tstyles.num}`}>{e.ref}</span>
                  <div className={styles.dtr}>
                    {e.pre !== null && e.post !== null ? (
                      <i
                        className={styles.ln}
                        style={{
                          insetInlineStart: X(Math.min(e.pre, e.post)),
                          inlineSize: X(Math.abs(e.post - e.pre) + 20),
                        }}
                      />
                    ) : null}
                    {e.pre !== null ? (
                      <i className={`${styles.dt} ${styles.pre}`} style={{ insetInlineStart: X(e.pre) }} />
                    ) : null}
                    {e.post !== null ? (
                      <i className={`${styles.dt} ${styles.post}`} style={{ insetInlineStart: X(e.post) }} />
                    ) : null}
                    {e.pre === null && e.post === null ? (
                      <span className={styles.none}>{t('ca_none')}</span>
                    ) : null}
                  </div>
                </div>
              ))}
          </Fragment>
        );
      })}
      <div className={styles.ax} aria-hidden="true">
        <div />
        <div>
          {ticks.map((v) => (
            <span key={v} style={cssVars({ '--x': X(v) })}>
              {v}
            </span>
          ))}
        </div>
      </div>
    </div>
  );

  const body =
    scope === 'within'
      ? programs.flatMap((p) => {
          const cs = sorted(cohorts.filter((g) => programOf(g.id) === p.id));
          if (!cs.length) return [];
          return [
            <tr key={`g-${p.id}`} className={styles.grp}>
              <th colSpan={heads.length} scope="rowgroup">
                {nm.program(p.id)} · {t('np', { count: p.agg.pairs })} · {t('th_chg')}{' '}
                {p.agg.pairs ? signedText(p.agg.change) : '—'}
              </th>
            </tr>,
            ...cs.map((g) => row(g, p.agg)),
          ];
        })
      : sorted(cohorts).map((g) => row(g, null));

  return (
    <div className={styles.wrap}>
      <ChartCard
        title={t('ca_m')}
        sub={t('ca_m_s')}
        right={
          <Seg<Scope>
            label={t('sc_l')}
            value={scope}
            onChange={setScope}
            items={[
              { id: 'across', label: t('sc_ac') },
              { id: 'within', label: t('sc_wi') },
            ]}
          />
        }
        chart={
          <>
            <div className={styles.lg}>
              <span>
                <i
                  style={{
                    inlineSize: 34,
                    background: 'linear-gradient(90deg,#FDF1D6,#F5C36A,#E3A53F)',
                    borderRadius: 4,
                  }}
                />
                {t('th_chg')}
              </span>
              <span className={styles.lo}>
                <i />
                {t('lg_low')}
              </span>
              <span className={styles.na}>
                <i />
                {t('np0')}
              </span>
            </div>
            <div
              className={styles.tw2}
              tabIndex={0}
              role="region"
              aria-label={`${t('ca_m')} · ${t('kb_scroll')}`}
            >
              <table className={styles.tbl}>
                <caption>
                  {t('ca_m')} — {t('syn_fx')}
                </caption>
                <thead>
                  <tr>
                    {heads.map((h, i) => {
                      const keys: (SortKey | null)[] = [
                        'name',
                        'n',
                        'pairs',
                        'cov',
                        'pre',
                        'post',
                        'chg',
                        ...(scope === 'within' ? [null] : []),
                        'prog',
                      ];
                      const k = keys[i];
                      return (
                        <th key={i} scope="col" aria-sort={k ? sortedAria(k) : undefined}>
                          {h}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>{body}</tbody>
              </table>
            </div>
          </>
        }
        foot={
          <Source>
            {t('nc')} {t('lowT', { min: MIN_PAIRS })}
          </Source>
        }
      />

      <ChartCard
        title={t('ca_d')}
        sub={t('ca_d_s')}
        chart={
          chosen.length ? (
            strip
          ) : (
            <div className={tstyles.empty} role="status">
              <b>{t('st_nr_t')}</b>
              <p>{t('st_nr_s')}</p>
            </div>
          )
        }
        table={
          <DataTable
            caption={t('ca_d')}
            heads={[t('th_coh'), t('th_pairs'), t('th_pre'), t('th_post'), t('th_chg'), t('th_cov')]}
            numeric={[2, 3, 5]}
            rows={chosen.map((g) => [
              nm.cohort(g.id as CohortKey),
              <SampleBadge key="p" pairs={g.agg.pairs} />,
              g.agg.pairs ? <Num key="a">{show(g.agg.preAvg)}</Num> : '—',
              g.agg.pairs ? <Num key="b">{show(g.agg.postAvg)}</Num> : '—',
              <Delta key="d" v={g.agg.pairs ? g.agg.change : null} />,
              <Num key="c">{g.agg.pairedCoverage ?? 0}%</Num>,
            ])}
          />
        }
        foot={<Source>{t('nc')}</Source>}
      />
    </div>
  );
}
