import type { ReactNode } from 'react';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import {
  coverageSegments,
  evidenceRows,
  gapRows,
  isInsufficient,
  participantRows,
  passportSummary,
  progressBands,
  skillRows,
  summarise,
} from './model';
import {
  ColumnChart,
  HRow,
  LegendPP,
  MIN_PAIRS,
  REFERENCE_RANGE,
  byCohort,
  byProgram,
  type ColumnGroup,
  type ScopedEnrolment,
  fmt,
} from './shared';
import { LIMIT_KEYS, SOURCE_KEYS } from './texts';
import type { GapBasis, ReportConfig, SectionId } from './types';
import {
  Banner,
  DeltaR,
  Frac,
  Ltr,
  Mini,
  Missing,
  Num,
  PairsText,
  an,
  f1,
  pct,
  rp,
  whole,
  type Ctx,
} from './ui';

/** What a section renders: chart/summary part, optional table alternative, controls, legend and footnote. */
export interface SectionOut {
  pre?: ReactNode;
  legend?: ReactNode;
  chart: ReactNode;
  table?: ReactNode;
  foot?: ReactNode;
}

export interface Env {
  data: AssessmentDataset;
  es: ScopedEnrolment[];
  cfg: ReportConfig;
  ctx: Ctx;
  /** Simulated "insufficient data" state: paired change is withheld everywhere. */
  forceInsufficient?: boolean;
  /** Simulated restricted state: participant rows are withheld. */
  restricted?: boolean;
  /** Interactive gap controls (screens only; the document shows the chosen values as text). */
  gap?: { onReference: (v: number) => void; onBasis: (b: GapBasis) => void };
}

const Src = ({ children }: { children: ReactNode }) => <p className={an.src}>{children}</p>;

/** Accessible, keyboard-scrollable table in the shared analytics style. */
export function Tbl({
  caption,
  heads,
  rows,
  numeric = [],
}: {
  caption: string;
  heads: ReactNode[];
  rows: ReactNode[][];
  numeric?: number[];
}) {
  return (
    <div className={an.tw2} tabIndex={0} role="region" aria-label={caption}>
      <table className={an.tbl}>
        <caption>{caption}</caption>
        <thead>
          <tr>
            {heads.map((h, i) => (
              <th key={i} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri}>
              {r.map((c, i) =>
                i === 0 ? (
                  <th key={i} scope="row">
                    {c}
                  </th>
                ) : (
                  <td key={i} className={numeric.includes(i) ? an.nm : undefined}>
                    {c}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const Stack = ({
  parts,
  label,
  small,
}: {
  parts: { cls: 'pair' | 'pre' | 'none'; n: number }[];
  label: string;
  small?: boolean;
}) => (
  <div className={`${rp.stack} ${small ? rp.sm : ''}`} role="img" aria-label={label}>
    {parts.map((p) => (p.n ? <i key={p.cls} className={rp[`s_${p.cls}`]} style={{ flex: p.n }} /> : null))}
  </div>
);

const share = (a: number, b: number): string => (b ? `${Math.round((a / b) * 100)}%` : '—');
const bandLabel = (id: string): string => (id === '100' ? '100%' : `${id.replace('-', '–')}%`);

type Group = ReturnType<typeof byProgram>[number] & { name: string };

function groupsOf(env: Env, by: 'program' | 'cohort'): Group[] {
  const { data, es, ctx } = env;
  return by === 'program'
    ? byProgram(data, es).map((g) => ({ ...g, name: ctx.names.program(g.id) }))
    : byCohort(data, es).map((g) => ({ ...g, name: ctx.names.cohort(g.id) }));
}

function pairColumns(env: Env, groups: Group[]): ColumnGroup[] {
  const { t } = env.ctx;
  return groups.map((g) => {
    const x = g.agg;
    const none = x.pairs === 0 || !!env.forceInsufficient;
    const low = x.pairs > 0 && x.pairs < MIN_PAIRS;
    return {
      key: g.id,
      label: g.name,
      sub: <PairsText n={env.forceInsufficient ? 0 : x.pairs} t={t} />,
      state: low ? 'small' : none ? 'none' : 'ok',
      series: none
        ? []
        : [
            { v: x.preAvg, tone: 'pre' },
            { v: x.postAvg, tone: 'post' },
          ],
      aria: `${g.name} — ${t('pre')} ${whole(x.preAvg)}, ${t('post')} ${whole(x.postAvg)}, ${t('np', { count: x.pairs })}`,
      tip: {
        head: g.name,
        rows: [
          [t('pre'), f1(x.preAvg)],
          [t('post'), f1(x.postAvg)],
          [t('th_chg'), f1(x.change)],
          [t('th_pairs'), String(x.pairs)],
        ],
        foot: t('nc'),
      },
      missingText: t('np0'),
    };
  });
}

const insufficientBanner = (env: Env) => (
  <Banner icon="info" title={env.ctx.t('ins_t')}>
    {env.ctx.t('ins_s')}
  </Banner>
);

const mean = (v: number[]) => (v.length ? v.reduce((x, y) => x + y, 0) / v.length : null);

type Builder = (env: Env) => SectionOut;

const BUILD: Record<SectionId, Builder> = {
  summary(env) {
    const { t } = env.ctx;
    const s = summarise(env.data, env.es);
    if (!s.agg.n) return { chart: <p className={rp.p}>{t('mw_zero')}</p> };
    const ins = isInsufficient(s.agg, env.forceInsufficient);
    const sign = (v: number) => `${fmt(v) > 0 ? '+' : fmt(v) < 0 ? '−' : ''}${Math.abs(fmt(v))}`;
    return {
      chart: (
        <div className={rp.sum}>
          <p>
            {t('sm_1', {
              e: t('pl_enr', { count: s.enrolments }),
              u: t('pl_par', { count: s.unique }),
              p: t('pl_prog', { count: s.programs }),
            })}
          </p>
          <p>
            {t('sm_2', {
              a: s.agg.pairs,
              b: t('pl_enr', { count: s.enrolments }),
              c: s.agg.pairedCoverage ?? 0,
            })}
          </p>
          <p>
            {ins || s.agg.change === null ? t('sm_3i') : t('sm_3', { n: s.agg.pairs, v: sign(s.agg.change) })}
          </p>
          <p>{t('sm_4')}</p>
          <p className={rp.mut}>{t('sm_5')}</p>
        </div>
      ),
    };
  },

  program(env) {
    const { t, names } = env.ctx;
    const rows = groupsOf(env, 'program').map((g) => {
      const p = env.data.programs.find((x) => x.id === g.id)!;
      return [
        names.program(p.id),
        <span key="s" className={`${rp.st} ${rp[`s_${p.status}`]}`}>
          {t(`s_${p.status}`)}
        </span>,
        p.start ? (
          <Ltr key="d">
            {p.start} → {p.end}
          </Ltr>
        ) : (
          <span key="d" className={rp.na}>
            {t('pr_none')}
          </span>
        ),
        t('pl_coh', { count: byCohort(env.data, g.rows).length }),
        p.skills.map((k) => names.skill(k)).join(env.ctx.lang === 'ar' ? '، ' : ', '),
      ];
    });
    return {
      chart: (
        <Tbl
          caption={`${t('S_program')} — ${t('syn_fx')}`}
          heads={[t('th_prog'), t('th_st'), t('th_dates'), t('th_coh'), t('th_sks')]}
          rows={rows}
        />
      ),
    };
  },

  enrol(env) {
    const { t, names } = env.ctx;
    const s = summarise(env.data, env.es);
    const rows: ReactNode[][] = [];
    for (const g of groupsOf(env, 'program'))
      for (const c of byCohort(env.data, g.rows))
        rows.push([
          names.program(g.id),
          names.cohort(c.id),
          <Num key="a">{c.rows.length}</Num>,
          <Num key="b">{new Set(c.rows.map((e) => e.ref)).size}</Num>,
        ]);
    rows.push([
      <b key="t">{t('total')}</b>,
      '',
      <Num key="a">{s.enrolments}</Num>,
      <Num key="b">{s.unique}</Num>,
    ]);
    return {
      chart: (
        <>
          <Mini
            items={[
              { label: t('dc_en'), value: s.enrolments },
              { label: t('dc_u'), value: s.unique },
            ]}
          />
          <Src>{t('dc_u_n')}</Src>
        </>
      ),
      table: (
        <Tbl
          caption={`${t('en_t')} — ${t('syn_fx')}`}
          heads={[t('th_prog'), t('th_coh'), t('th_n'), t('th_u')]}
          rows={rows}
          numeric={[2, 3]}
        />
      ),
    };
  },

  progress(env) {
    const { t } = env.ctx;
    const s = summarise(env.data, env.es);
    const bands = progressBands(env.es);
    const max = Math.max(4, Math.ceil(Math.max(...bands.map((b) => b.count)) / 4) * 4);
    const groups: ColumnGroup[] = bands.map((b) => ({
      key: b.id,
      label: <Ltr>{bandLabel(b.id)}</Ltr>,
      series: [{ v: b.count, tone: 'gd' }],
      aria: `${bandLabel(b.id)}: ${b.count}`,
      tip: { head: bandLabel(b.id), rows: [[t('th_cnt'), String(b.count)]], foot: t('syn_n') },
    }));
    return {
      chart: (
        <>
          <Mini
            items={[
              {
                label: t('th_pg'),
                value: s.agg.progressAvg === null ? '—' : `${Math.round(s.agg.progressAvg)}%`,
              },
              { label: t('pg_f'), value: <Frac a={s.agg.finished} b={s.agg.n} /> },
            ]}
          />
          <ColumnChart groups={groups} max={max} height={170} minGroup={54} label={t('pg_t')} />
        </>
      ),
      table: (
        <Tbl
          caption={`${t('pg_t')} — ${t('syn_fx')}`}
          heads={[t('th_band'), t('th_cnt'), t('th_share')]}
          rows={bands.map((b) => [
            <Ltr key="b">{bandLabel(b.id)}</Ltr>,
            <Num key="c">{b.count}</Num>,
            <Num key="s">{share(b.count, s.agg.n)}</Num>,
          ])}
          numeric={[1, 2]}
        />
      ),
      foot: <Src>{t('pg_s')}</Src>,
    };
  },

  coverage(env) {
    const { t } = env.ctx;
    const a = summarise(env.data, env.es).agg;
    const seg = coverageSegments(a);
    const items = [
      { cls: 'pair' as const, label: t('cv_pair'), n: seg.pair },
      { cls: 'pre' as const, label: t('cv_pre'), n: seg.preOnly },
      { cls: 'none' as const, label: t('cv_none'), n: seg.none },
    ];
    return {
      chart: (
        <>
          <Stack parts={items} label={items.map((s) => `${s.label} ${s.n}`).join(', ')} />
          <ul className={rp.sl}>
            {items.map((s) => (
              <li key={s.cls}>
                <i className={rp[`s_${s.cls}`]} />
                <span>{s.label}</span>
                <b className={rp.num}>{s.n}</b>
                <small>{share(s.n, a.n)}</small>
              </li>
            ))}
          </ul>
          <Src>
            {t('dc_pre')}: <Frac a={a.withPre} b={a.n} /> · {t('dc_post')}: <Frac a={a.withPost} b={a.n} /> ·{' '}
            {t('dc_pair')}: <Frac a={a.pairs} b={a.n} />
          </Src>
        </>
      ),
      table: (
        <Tbl
          caption={`${t('cv_t')} — ${t('syn_fx')}`}
          heads={[t('th_ind'), t('th_cnt'), t('th_share')]}
          rows={items.map((s) => [s.label, <Num key="n">{s.n}</Num>, <Num key="s">{share(s.n, a.n)}</Num>])}
          numeric={[1, 2]}
        />
      ),
    };
  },

  paired(env) {
    const { t } = env.ctx;
    const a = summarise(env.data, env.es).agg;
    const ins = isInsufficient(a, env.forceInsufficient);
    const gs = groupsOf(env, 'program');
    return {
      legend: ins ? undefined : <LegendPP missing />,
      pre: ins ? (
        insufficientBanner(env)
      ) : (
        <Mini
          items={[
            { label: t('pa_k'), value: a.pairs },
            { label: t('th_pre'), value: f1(a.preAvg) },
            { label: t('th_post'), value: f1(a.postAvg) },
            { label: t('pa_avg'), value: f1(a.change), sub: t('pts_unit') },
          ]}
        />
      ),
      chart: ins ? null : <ColumnChart groups={pairColumns(env, gs)} label={t('pa_by')} minGroup={90} />,
      table: (
        <Tbl
          caption={`${t('pa_by')} — ${t('syn_fx')}`}
          heads={[t('th_prog'), t('th_pairs'), t('th_cov'), t('th_pre'), t('th_post'), t('th_chg')]}
          rows={gs.map((g) => {
            const ok = g.agg.pairs > 0 && !ins;
            return [
              g.name,
              <PairsText key="p" n={ins ? 0 : g.agg.pairs} t={t} />,
              <Num key="c">{pct(g.agg.pairedCoverage)}</Num>,
              ok ? <Num key="a">{f1(g.agg.preAvg)}</Num> : '—',
              ok ? <Num key="b">{f1(g.agg.postAvg)}</Num> : '—',
              <DeltaR key="d" v={ok ? g.agg.change : null} t={t} detail />,
            ];
          })}
          numeric={[2, 3, 4]}
        />
      ),
      foot: (
        <>
          <div className={rp.ind}>
            <h4>{t('pa_ind')}</h4>
            <p>{t('pa_ind_s')}</p>
            <Tbl
              caption={t('pa_ind')}
              heads={[t('th_ind'), t('th_n'), t('th_avg')]}
              rows={[
                [
                  t('pre'),
                  <Num key="a">{a.withPre}</Num>,
                  a.withPre ? <Num key="b">{f1(mean(a.preScores))}</Num> : '—',
                ],
                [
                  t('post'),
                  <Num key="c">{a.withPost}</Num>,
                  a.withPost ? <Num key="d">{f1(mean(a.postScores))}</Num> : '—',
                ],
              ]}
              numeric={[1, 2]}
            />
          </div>
          <Src>{t('nc')}</Src>
        </>
      ),
    };
  },

  cohorts(env) {
    const { t } = env.ctx;
    const gs = groupsOf(env, 'cohort');
    const ins = !!env.forceInsufficient;
    return {
      legend: ins ? undefined : <LegendPP missing />,
      chart: ins ? (
        insufficientBanner(env)
      ) : (
        <ColumnChart groups={pairColumns(env, gs)} label={t('pa_cohs')} minGroup={80} />
      ),
      table: (
        <Tbl
          caption={`${t('S_cohorts')} — ${t('syn_fx')}`}
          heads={[t('th_coh'), t('th_n'), t('th_pairs'), t('th_cov'), t('th_pre'), t('th_post'), t('th_chg')]}
          rows={gs.map((g) => {
            const x = g.agg;
            const ok = x.pairs > 0 && !ins;
            return [
              g.name,
              <Num key="n">{x.n}</Num>,
              <PairsText key="p" n={x.pairs} t={t} />,
              <Num key="c">{pct(x.pairedCoverage)}</Num>,
              ok ? <Num key="a">{f1(x.preAvg)}</Num> : '—',
              ok ? <Num key="b">{f1(x.postAvg)}</Num> : '—',
              <DeltaR key="d" v={ok ? x.change : null} t={t} detail />,
            ];
          })}
          numeric={[1, 3, 4, 5]}
        />
      ),
      foot: <Src>{t('nc')}</Src>,
    };
  },

  skills(env) {
    const { t, names } = env.ctx;
    const ins = !!env.forceInsufficient;
    const rows = skillRows(env.es);
    const groups: ColumnGroup[] = rows.map((r) => {
      const nm = names.skill(r.skill);
      const none = r.pairs === 0 || ins;
      const low = r.pairs > 0 && r.pairs < MIN_PAIRS;
      return {
        key: r.skill,
        label: nm,
        sub: <PairsText n={ins ? 0 : r.pairs} t={t} />,
        state: low ? 'small' : none ? 'none' : 'ok',
        flag: low ? (
          <span className={rp.flag}>
            <TIcon name="warn" />
            {t('lowF', { n: r.pairs })}
          </span>
        ) : undefined,
        series: none
          ? []
          : [
              { v: r.preP, tone: 'pre' },
              { v: r.postP, tone: 'post' },
            ],
        aria: `${nm} — ${t('pre')} ${whole(r.preP)}, ${t('post')} ${whole(r.postP)}, ${t('np', { count: r.pairs })}`,
        tip: {
          head: nm,
          rows: [
            [t('pre'), f1(r.preP)],
            [t('post'), f1(r.postP)],
            [t('th_chg'), f1(r.change)],
            [t('th_pairs'), String(r.pairs)],
          ],
          foot: t('nc'),
        },
        missingText: t('np0'),
      };
    });
    return {
      legend: <LegendPP missing small />,
      chart: <ColumnChart groups={groups} label={t('sk_t')} minGroup={96} />,
      table: (
        <Tbl
          caption={`${t('sk_t')} — ${t('syn_fx')}`}
          heads={[
            t('th_sk'),
            t('th_pairs'),
            `${t('th_np')} / ${t('th_nq')}`,
            t('th_pre'),
            t('th_post'),
            t('th_chg'),
            t('sk_ind'),
          ]}
          rows={rows.map((r) => {
            const ok = r.pairs > 0 && !ins;
            return [
              names.skill(r.skill),
              <PairsText key="p" n={ins ? 0 : r.pairs} t={t} />,
              <span key="n">
                <Num>{r.nPre}</Num> / <Num>{r.nPost}</Num>
              </span>,
              ok ? <Num key="a">{f1(r.preP)}</Num> : '—',
              ok ? <Num key="b">{f1(r.postP)}</Num> : '—',
              <DeltaR key="d" v={ok ? r.change : null} t={t} detail />,
              r.preAll === null ? (
                <Missing key="i" t={t} />
              ) : (
                <span key="i">
                  <Num>{f1(r.preAll)}</Num> →{' '}
                  {r.postAll === null ? <Missing t={t} /> : <Num>{f1(r.postAll)}</Num>}
                </span>
              ),
            ];
          })}
          numeric={[3, 4]}
        />
      ),
      foot: <Src>{t('sg_note')}</Src>,
    };
  },

  gaps(env) {
    const { t, names } = env.ctx;
    const basis = env.cfg.gapBasis;
    const reference = env.cfg.gapReference;
    const rows = gapRows(env.es, basis, reference);
    const counts = Object.fromEntries(skillRows(env.es).map((r) => [r.skill, r]));
    const basisName = t(basis === 'pre' ? 'g_pre' : 'g_post');
    const controls = env.gap ? (
      <>
        <div className={rp.refbar}>
          <label className={an.lb} htmlFor="rp-ref">
            {t('sg_ref')}
          </label>
          <input
            id="rp-ref"
            type="range"
            min={REFERENCE_RANGE.min}
            max={REFERENCE_RANGE.max}
            step={1}
            value={reference}
            aria-valuetext={String(reference)}
            onChange={(e) => env.gap?.onReference(Number(e.target.value))}
          />
          <output className={rp.num} htmlFor="rp-ref">
            {reference}
          </output>
          <div className={rp.seg} role="group" aria-label={t('sg_basis')}>
            {(['pre', 'post'] as const).map((b) => (
              <button key={b} type="button" aria-pressed={basis === b} onClick={() => env.gap?.onBasis(b)}>
                {t(b === 'pre' ? 'g_pre' : 'g_post')}
              </button>
            ))}
          </div>
        </div>
        <Src>{t('sg_ref_n')}</Src>
      </>
    ) : (
      <Src>
        {t('sg_ref')}: <Num>{reference}</Num> · {t('sg_basis')}: {basisName}. {t('sg_ref_n')}
      </Src>
    );
    return {
      pre: controls,
      legend: (
        <div className={an.lg}>
          <span className={an.post}>
            <i />
            {basisName}
          </span>
          <span className={an.ref}>
            <i />
            {t('sg_ref')}
          </span>
          <span className={an.na}>
            <i />
            {t('sg_nod')}
          </span>
        </div>
      ),
      chart: (
        <div className={an.hb}>
          {rows.map((r, i) => {
            const nm = names.skill(r.skill);
            return (
              <div key={r.skill} className={rp.rk}>
                <span className={`${rp.no} ${r.gap === null ? rp.dim : ''}`}>
                  <Num>{i + 1}</Num>
                </span>
                {r.level === null ? (
                  <HRow name={nm} width={null} value={t('sg_nod')} aria={`${nm} — ${t('sg_nod')}`} />
                ) : (
                  <HRow
                    name={nm}
                    badge={<small>{t('sample_n_r', { n: r.n })}</small>}
                    width={Math.round(r.level)}
                    reference={reference}
                    value={
                      <>
                        <b className={rp.num}>{whole(r.level)}</b> ·{' '}
                        {r.gap !== null && r.gap > 0 ? t('sg_gapn', { v: f1(r.gap) }) : t('sg_met')}
                      </>
                    }
                    aria={`${nm} — ${t('th_lv')} ${whole(r.level)}, ${t('sg_ref')} ${reference}, ${t('sample_n_r', { n: r.n })}`}
                    tip={{
                      head: nm,
                      rows: [
                        [t('th_lv'), f1(r.level)],
                        [t('sg_ref'), String(reference)],
                        [t('th_gap'), r.gap === null ? '—' : f1(r.gap)],
                        [t('smp_l'), String(r.n)],
                      ],
                      foot: t('sg_note'),
                    }}
                  />
                )}
              </div>
            );
          })}
        </div>
      ),
      table: (
        <Tbl
          caption={`${t('S_gaps')} — ${t('syn_fx')}`}
          heads={[t('th_sk'), t('th_lv'), `${t('th_np')} / ${t('th_nq')}`, t('th_ref'), t('th_gap')]}
          rows={rows.map((r) => [
            names.skill(r.skill),
            r.level === null ? <Missing key="m" t={t} /> : <Num key="l">{f1(r.level)}</Num>,
            <span key="n">
              <Num>{counts[r.skill].nPre}</Num> / <Num>{counts[r.skill].nPost}</Num>
            </span>,
            <Num key="r">{reference}</Num>,
            r.gap === null ? '—' : <Num key="g">{r.gap > 0 ? f1(r.gap) : '0'}</Num>,
          ])}
          numeric={[1, 3, 4]}
        />
      ),
      foot: (
        <Src>
          {t('g_ord')} {t('sg_note')}
        </Src>
      ),
    };
  },

  evidence(env) {
    const { t, names } = env.ctx;
    const rows = evidenceRows(env.es);
    const T = rows.reduce((a, r) => ({ c: a.c + r.complete, p: a.p + r.partial, z: a.z + r.none }), {
      c: 0,
      p: 0,
      z: 0,
    });
    return {
      legend: (
        <ul className={`${rp.sl} ${rp.inl}`}>
          <li>
            <i className={rp.s_pair} />
            <span>{t('ev_c')}</span>
            <b className={rp.num}>{T.c}</b>
          </li>
          <li>
            <i className={rp.s_pre} />
            <span>{t('ev_p')}</span>
            <b className={rp.num}>{T.p}</b>
          </li>
          <li>
            <i className={rp.s_none} />
            <span>{t('ev_n')}</span>
            <b className={rp.num}>{T.z}</b>
          </li>
        </ul>
      ),
      chart: (
        <div className={rp.evl}>
          {rows.map((r) => {
            const nm = names.skill(r.skill);
            const total = r.complete + r.partial + r.none;
            return (
              <div key={r.skill} className={rp.evr}>
                <span className={rp.nm}>{nm}</span>
                <Stack
                  small
                  label={`${nm}: ${t('ev_c')} ${r.complete}, ${t('ev_p')} ${r.partial}, ${t('ev_n')} ${r.none}`}
                  parts={[
                    { cls: 'pair', n: r.complete },
                    { cls: 'pre', n: r.partial },
                    { cls: 'none', n: r.none },
                  ]}
                />
                <span className={rp.ct}>
                  <Frac a={r.complete} b={total} />
                </span>
              </div>
            );
          })}
        </div>
      ),
      table: (
        <Tbl
          caption={`${t('ev_t')} — ${t('syn_fx')}`}
          heads={[t('th_sk'), t('ev_c'), t('ev_p'), t('ev_n'), t('slots_h')]}
          rows={[
            ...rows.map((r) => [
              names.skill(r.skill),
              <Num key="a">{r.complete}</Num>,
              <Num key="b">{r.partial}</Num>,
              <Num key="c">{r.none}</Num>,
              <Num key="d">{r.complete + r.partial + r.none}</Num>,
            ]),
            [
              <b key="t">{t('total')}</b>,
              <Num key="a">{T.c}</Num>,
              <Num key="b">{T.p}</Num>,
              <Num key="c">{T.z}</Num>,
              <Num key="d">{T.c + T.p + T.z}</Num>,
            ],
          ]}
          numeric={[1, 2, 3, 4]}
        />
      ),
      foot: <Src>{t('ev_s')}</Src>,
    };
  },

  partprog(env) {
    const { t, names } = env.ctx;
    if (env.restricted)
      return {
        chart: (
          <Banner tone="lock" icon="lock" title={t('rs_t')}>
            {t('rs_s')}
          </Banner>
        ),
      };
    if (env.cfg.participantDetail !== 'pseudonymous') {
      const bands = progressBands(env.es);
      return {
        chart: (
          <>
            <Banner icon="info" title={t('pp_agg')}>
              {t('pp_agg_s')}
            </Banner>
            <Tbl
              caption={`${t('S_partprog')} — ${t('syn_fx')}`}
              heads={[t('th_band'), t('th_cnt')]}
              rows={bands.map((b) => [<Ltr key="b">{bandLabel(b.id)}</Ltr>, <Num key="c">{b.count}</Num>])}
              numeric={[1]}
            />
          </>
        ),
      };
    }
    const rows = participantRows(env.es).map((p) => [
      <Ltr key="r">{p.ref}</Ltr>,
      <div key="p" className={rp.stk}>
        {p.enrolments.map((e, i) => (
          <span key={i}>
            {names.program(e.programId)} · {names.cohort(e.cohort)}
          </span>
        ))}
      </div>,
      <div key="g" className={rp.stk}>
        {p.enrolments.map((e, i) => (
          <Num key={i}>{e.progress}%</Num>
        ))}
      </div>,
      <div key="a" className={rp.stk}>
        {p.enrolments.map((e, i) =>
          e.pre === null ? <Missing key={i} t={t} /> : <Num key={i}>{e.pre}</Num>,
        )}
      </div>,
      <div key="b" className={rp.stk}>
        {p.enrolments.map((e, i) =>
          e.post === null ? <Missing key={i} t={t} /> : <Num key={i}>{e.post}</Num>,
        )}
      </div>,
      <div key="c" className={rp.stk}>
        {p.enrolments.map((e, i) =>
          e.pre !== null && e.post !== null ? (
            <DeltaR key={i} v={e.post - e.pre} t={t} />
          ) : (
            <Missing key={i} t={t} />
          ),
        )}
      </div>,
    ]);
    return {
      chart: (
        <>
          <Src>{t('pp_nr')}</Src>
          <Tbl
            caption={`${t('pp_rows')} — ${t('syn_fx')}`}
            heads={[
              t('th_pid'),
              `${t('th_prog')} · ${t('th_coh')}`,
              t('th_pr'),
              t('pre_s'),
              t('post_s'),
              t('th_chg'),
            ]}
            rows={rows}
            numeric={[2, 3, 4]}
          />
        </>
      ),
    };
  },

  passport(env) {
    const { t } = env.ctx;
    const p = passportSummary(env.es);
    return {
      chart: (
        <>
          <p className={rp.p}>{t('pa2_agg', { a: p.withPaired, b: p.participants })}</p>
          <Src>{t('pa2_n')}</Src>
          {env.restricted ? (
            <Banner tone="lock" icon="lock" title={t('rs_t')}>
              {t('rs_s')}
            </Banner>
          ) : null}
        </>
      ),
    };
  },

  portfolio(env) {
    const { t, names } = env.ctx;
    const gs = groupsOf(env, 'program');
    const cs = groupsOf(env, 'cohort');
    const cohortProgram = (k: string) =>
      env.data.cohorts[k as keyof typeof env.data.cohorts]?.programId ?? '';
    return {
      chart: (
        <>
          <h4 className={rp.h4}>{t('po_cov')}</h4>
          <div className={an.hb}>
            {gs.map((g) => (
              <HRow
                key={g.id}
                name={g.name}
                width={g.agg.pairedCoverage ?? 0}
                tone="cv"
                value={
                  <>
                    <b className={rp.num}>{pct(g.agg.pairedCoverage)}</b> ·{' '}
                    <PairsText n={g.agg.pairs} t={t} />
                  </>
                }
                aria={`${g.name} — ${t('th_cov')} ${pct(g.agg.pairedCoverage)}, ${t('np', { count: g.agg.pairs })}`}
                tip={{
                  head: g.name,
                  rows: [
                    [t('th_cov'), pct(g.agg.pairedCoverage)],
                    [t('th_pairs'), String(g.agg.pairs)],
                    [t('th_n'), String(g.agg.n)],
                  ],
                  foot: t('po_n'),
                }}
              />
            ))}
          </div>
        </>
      ),
      table: (
        <>
          <h4 className={rp.h4}>{t('po_p')}</h4>
          <Tbl
            caption={`${t('po_p')} — ${t('syn_fx')}`}
            heads={[t('th_prog'), t('th_st'), t('th_n'), t('th_u'), t('th_cov'), t('th_chg'), t('th_pg')]}
            rows={gs.map((g) => {
              const p = env.data.programs.find((x) => x.id === g.id)!;
              const ok = g.agg.pairs > 0 && !isInsufficient(g.agg, env.forceInsufficient);
              return [
                g.name,
                <span key="s" className={`${rp.st} ${rp[`s_${p.status}`]}`}>
                  {t(`s_${p.status}`)}
                </span>,
                <Num key="n">{g.agg.n}</Num>,
                <Num key="u">{new Set(g.rows.map((e) => e.ref)).size}</Num>,
                <span key="c">
                  <Num>{pct(g.agg.pairedCoverage)}</Num> <PairsText n={g.agg.pairs} t={t} />
                </span>,
                <DeltaR key="d" v={ok ? g.agg.change : null} t={t} detail />,
                <Num key="p">{g.agg.progressAvg === null ? '—' : `${Math.round(g.agg.progressAvg)}%`}</Num>,
              ];
            })}
            numeric={[2, 3]}
          />
          <h4 className={rp.h4}>{t('po_c')}</h4>
          <Tbl
            caption={`${t('po_c')} — ${t('syn_fx')}`}
            heads={[t('th_coh'), t('th_prog'), t('th_n'), t('th_cov'), t('th_pairs'), t('th_chg')]}
            rows={cs.map((c) => {
              const ok = c.agg.pairs > 0 && !isInsufficient(c.agg, env.forceInsufficient);
              return [
                c.name,
                names.program(cohortProgram(c.id)),
                <Num key="n">{c.agg.n}</Num>,
                <Num key="p">{pct(c.agg.pairedCoverage)}</Num>,
                <PairsText key="q" n={c.agg.pairs} t={t} />,
                <DeltaR key="d" v={ok ? c.agg.change : null} t={t} detail />,
              ];
            })}
            numeric={[2, 3]}
          />
        </>
      ),
      foot: <Src>{t('po_n')}</Src>,
    };
  },

  insights(env) {
    const { t } = env.ctx;
    return {
      chart: (
        <>
          <Banner icon="info" title={t('in_t')}>
            {t('in_s')}
          </Banner>
          <div className={rp.un2} role="note">
            <TIcon name="lock" />
            <div>
              <b>{t('in_u')}</b>
              <p>{t('in_us')}</p>
            </div>
          </div>
        </>
      ),
    };
  },

  limits(env) {
    const { t } = env.ctx;
    return {
      chart: (
        <ul className={rp.li}>
          {LIMIT_KEYS.map((k) => (
            <li key={k}>{t(k)}</li>
          ))}
        </ul>
      ),
    };
  },

  sources(env) {
    const { t } = env.ctx;
    const { data } = env;
    return {
      chart: (
        <>
          <ul className={rp.so}>
            {SOURCE_KEYS.map((k, i) => (
              <li key={k}>
                <b>{t(k)}</b>
                <span>
                  {i === 0
                    ? t('so_1d', {
                        a: data.enrolments.length,
                        b: data.records.length,
                        c: new Set(data.enrolments.map((e) => e.participantRef)).size,
                      })
                    : t(`${k}d`)}
                </span>
              </li>
            ))}
          </ul>
          <Src>{t('syn_fx')}</Src>
        </>
      ),
    };
  },
};

export const buildSection = (id: SectionId, env: Env): SectionOut => BUILD[id](env);
