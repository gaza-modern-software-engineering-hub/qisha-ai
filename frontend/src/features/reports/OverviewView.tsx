import { useRef } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset, CohortKey } from '../assessments/types';
import { Chip } from './controls';
import { REPORT_TYPES } from './catalog';
import { SAMPLES } from './fixtures/samples';
import { analyse } from './labels';
import { coverageOf, defaultConfig, filterSamples, sampleCoverage, sanitizeFilters } from './model';
import { rpPaths } from './paths';
import { Seg, StateBox } from './shared';
import type { ReportConfig, ReportTypeId, SampleEntry } from './types';
import { Frac, Ltr, Num, Sel, an, cssVars, pct, rp, tstyles, useCtx, type Ctx } from './ui';

const KEYS = ['q', 'type', 'prog', 'coh', 'per', 'st'] as const;
type Key = (typeof KEYS)[number];

/** Filters and the cards/table switch live in the URL, so a filtered overview can be shared as a link. */
function useParams2(data: AssessmentDataset) {
  const [params, setParams] = useSearchParams();
  const get = (k: Key) => params.get(k) ?? (k === 'q' ? '' : 'all');
  const { filters, invalid } = sanitizeFilters(data, {
    q: get('q'),
    type: get('type'),
    programId: get('prog'),
    cohort: get('coh'),
    period: get('per'),
    status: get('st'),
  });
  const URL_KEY = {
    q: 'q',
    type: 'type',
    programId: 'prog',
    cohort: 'coh',
    period: 'per',
    status: 'st',
  } as const;
  const layout = params.get('layout') === 'table' ? 'table' : 'cards';
  const update = (patch: Partial<Record<Key | 'layout', string>>) => {
    const next = new URLSearchParams(params);
    for (const bad of invalid) next.delete(URL_KEY[bad]);
    for (const [k, v] of Object.entries(patch)) {
      if (!v || v === 'all' || (k === 'layout' && v === 'cards')) next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const reset = () => {
    const next = new URLSearchParams(params);
    for (const k of KEYS) next.delete(k);
    setParams(next, { replace: true });
  };
  const active = filters.q !== '' || Object.values({ ...filters, q: 'all' }).some((v) => v !== 'all');
  return { filters, layout, update, reset, active };
}

const TYPE_ICON = Object.fromEntries(REPORT_TYPES.map((r) => [r.id, r.icon]));

function sampleTitle(ctx: Ctx, s: SampleEntry): string {
  return `${ctx.t(`ty_${s.type}`)} — ${s.programId === 'all' ? ctx.t('a_all_p') : ctx.names.program(s.programId)}`;
}
const samplePeriod = (ctx: Ctx, s: SampleEntry) => ctx.t({ all: 'd_all', h1: 'd_h1', h2: 'd_h2' }[s.period]);
function sampleScope(ctx: Ctx, s: SampleEntry) {
  const p = s.programId === 'all' ? ctx.t('a_all_p') : ctx.names.program(s.programId);
  return s.cohort === 'all' ? p : `${p} · ${ctx.names.cohort(s.cohort)}`;
}
const STATUS_ICON = { rv: 'check', dr: 'dash', pt: 'warn', ua: 'lock' } as const;

export function OverviewView({
  data,
  cfg,
  onSelectType,
  onOpenSample,
  empty,
  noMatch,
}: {
  data: AssessmentDataset;
  cfg: ReportConfig;
  onSelectType: (id: ReportTypeId) => void;
  onOpenSample: (s: SampleEntry) => void;
  /** Simulated "nothing configured yet": no sample entries are listed. */
  empty?: boolean;
  /** Simulated "no results": every filter combination matches nothing. */
  noMatch?: boolean;
}) {
  const ctx = useCtx(data);
  const { t, names } = ctx;
  const navigate = useNavigate();
  const { filters, layout, update, reset, active } = useParams2(data);
  const searchRef = useRef<HTMLInputElement>(null);

  const all = analyse(data, {
    ...defaultConfig(ctx.lang),
    type: 'institution',
    programId: 'all',
    cohort: 'all',
  });
  const everyone = coverageOf(all.es);
  const available = REPORT_TYPES.filter((r) => !r.unavailable).length;
  const label = (s: SampleEntry) => sampleTitle(ctx, s);
  const list = empty || noMatch ? [] : filterSamples(data, SAMPLES, filters, label);

  const kpis = [
    {
      icon: 'reports',
      label: t('k_ty'),
      value: available,
      sub: t('k_ty_s', { a: available, b: REPORT_TYPES.length }),
      bar: null as number | null,
    },
    { icon: 'book', label: t('k_sm'), value: SAMPLES.length, sub: t('k_sm_s'), bar: null },
    {
      icon: 'participants',
      label: t('k_u'),
      value: all.sum.unique,
      sub: t('k_u_s', { n: all.sum.enrolments }),
      bar: null,
    },
    {
      icon: 'layers',
      label: t('k_pc'),
      value: pct(all.sum.agg.pairedCoverage),
      sub: t('k_pc_s', { a: all.sum.agg.pairs, b: all.sum.agg.n }),
      bar: all.sum.agg.pairedCoverage,
    },
    {
      icon: 'assessments',
      label: t('k_dc'),
      value: pct(everyone.slots ? Math.round((everyone.scored / everyone.slots) * 100) : null),
      sub: t('k_dc_s'),
      bar: everyone.slots ? Math.round((everyone.scored / everyone.slots) * 100) : null,
    },
  ];

  const cohorts = (Object.keys(data.cohorts) as CohortKey[]).filter(
    (c) => filters.programId === 'all' || data.cohorts[c].programId === filters.programId,
  );
  const start = (s: SampleEntry) => {
    onOpenSample(s);
    void navigate(rpPaths.config);
  };

  return (
    <div className={rp.wrap}>
      <div className={rp.kp} role="list">
        {kpis.map((k) => (
          <div key={k.label} className={`${tstyles.card} ${rp.kpi}`} role="listitem">
            <span className={rp.ki}>
              <TIcon name={k.icon} />
            </span>
            <div className={rp.kb}>
              <div className={rp.kl}>{k.label}</div>
              <div className={`${rp.kv} ${rp.num}`}>{k.value}</div>
              <div className={rp.ks}>{k.sub}</div>
              {k.bar !== null ? (
                <div className={rp.kbar} role="img" aria-label={`${k.label}: ${k.bar}%`}>
                  <i style={cssVars({ '--v': `${k.bar}%` })} />
                </div>
              ) : null}
            </div>
          </div>
        ))}
      </div>

      <section className={`${tstyles.card} ${rp.pad}`} aria-labelledby="rp-cats">
        <h2 id="rp-cats" className={rp.h2}>
          {t('ov_cat')}
        </h2>
        <p className={rp.mut}>{t('ov_cat_s')}</p>
        <ul className={rp.cats}>
          {REPORT_TYPES.map((r) => {
            const on = cfg.type === r.id;
            return (
              <li key={r.id} className={`${rp.cat} ${on ? rp.on : ''} ${r.unavailable ? rp.un : ''}`}>
                <span className={rp.ci}>
                  <TIcon name={TYPE_ICON[r.id]} />
                </span>
                <h3>{t(`ty_${r.id}`)}</h3>
                <p>{t(`td_${r.id === 'cohort' ? 'cohort' : r.id}`)}</p>
                {r.unavailable ? (
                  <>
                    <Chip tone="ua" icon="lock">
                      {t('ty_un')}
                    </Chip>
                    <p>{t('ty_un_d')}</p>
                  </>
                ) : (
                  <button
                    type="button"
                    className={`${tstyles.bt} ${on ? tstyles.pr : tstyles.gh} ${tstyles.sm}`}
                    aria-pressed={on}
                    aria-label={t('ty_set', { x: t(`ty_${r.id}`) })}
                    onClick={() => onSelectType(r.id)}
                  >
                    <TIcon name={on ? 'check' : 'arrow'} />
                    {on ? t('ov_sel') : t('ov_pick')}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
        <div className={rp.cta}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`}
            onClick={() => void navigate(rpPaths.config)}
          >
            <TIcon name="sliders" />
            {t('ov_cfg')}
          </button>
        </div>
      </section>

      <section aria-labelledby="rp-samples">
        <div className={`${rp.rh} ${rp.row}`}>
          <div>
            <h2 id="rp-samples" className={rp.h2}>
              {t('ov_rec')}
            </h2>
            <p className={rp.mut}>{t('ov_rec_s')}</p>
          </div>
          <Seg
            label={t('vw_sw')}
            value={layout}
            onChange={(v) => update({ layout: v })}
            items={[
              { id: 'cards', label: t('vw_c'), icon: 'grid' },
              { id: 'table', label: t('vw_t'), icon: 'list' },
            ]}
          />
        </div>

        <section className={`${tstyles.card} ${an.fb}`} aria-label={t('f_l')}>
          <div className={an.fr} role="search">
            <div className={`${an.f} ${an.grow}`}>
              <label className={an.lb} htmlFor="rp-q">
                {t('f_q')}
              </label>
              <div className={tstyles.qFld}>
                <TIcon name="search" />
                <input
                  id="rp-q"
                  ref={searchRef}
                  type="search"
                  autoComplete="off"
                  value={filters.q}
                  onChange={(e) => update({ q: e.target.value })}
                />
                {filters.q ? (
                  <button
                    type="button"
                    className={tstyles.clr}
                    aria-label={t('f_clr')}
                    onClick={() => {
                      update({ q: '' });
                      searchRef.current?.focus();
                    }}
                  >
                    <TIcon name="close" />
                  </button>
                ) : null}
              </div>
            </div>
            <Sel
              id="rp-f-type"
              label={t('f_ty')}
              value={filters.type}
              onChange={(v) => update({ type: v })}
              options={[
                ['all', t('a_ty')],
                ...REPORT_TYPES.map((r): [string, string] => [r.id, t(`ty_${r.id}`)]),
              ]}
            />
            <Sel
              id="rp-f-prog"
              label={t('f_prog')}
              value={filters.programId}
              onChange={(v) => update({ prog: v, coh: 'all' })}
              options={[
                ['all', t('a_prog')],
                ...data.programs.map((p): [string, string] => [p.id, names.program(p.id)]),
              ]}
            />
            <Sel
              id="rp-f-coh"
              label={t('f_coh')}
              value={filters.cohort}
              onChange={(v) => update({ coh: v })}
              options={[['all', t('a_coh')], ...cohorts.map((c): [string, string] => [c, names.cohort(c)])]}
            />
            <Sel
              id="rp-f-per"
              label={t('f_dt')}
              value={filters.period}
              onChange={(v) => update({ per: v })}
              options={[
                ['all', t('a_dt')],
                ['h1', t('d_h1')],
                ['h2', t('d_h2')],
              ]}
            />
            <Sel
              id="rp-f-st"
              label={t('f_st')}
              value={filters.status}
              onChange={(v) => update({ st: v })}
              options={[
                ['all', t('a_st')],
                ['rv', t('st_rv')],
                ['dr', t('st_dr')],
                ['pt', t('st_pt')],
                ['ua', t('st_ua')],
              ]}
            />
            <div className={an.push}>
              {active ? (
                <button type="button" className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} onClick={reset}>
                  <TIcon name="close" />
                  {t('f_reset')}
                </button>
              ) : null}
            </div>
          </div>
          <p className={rp.cnt} role="status" aria-live="polite">
            {t('f_cnt', { a: list.length, b: empty ? 0 : SAMPLES.length })}
          </p>
        </section>

        {empty ? (
          <StateBox kind="nd" title={t('st_e_t')} body={t('st_e_s')} />
        ) : list.length === 0 ? (
          <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={reset} />
        ) : layout === 'cards' ? (
          <ul className={rp.sg}>
            {list.map((s) => (
              <SampleCard key={s.id} data={data} ctx={ctx} s={s} onOpen={start} />
            ))}
          </ul>
        ) : (
          <SampleTable data={data} ctx={ctx} list={list} onOpen={start} />
        )}
      </section>
    </div>
  );
}

function SampleChips({ ctx, s }: { ctx: Ctx; s: SampleEntry }) {
  const { t } = ctx;
  return (
    <>
      <Chip tone="smp" icon="flask">
        {t('smp')}
      </Chip>
      <Chip tone={s.status} icon={STATUS_ICON[s.status]}>
        {t(`st_${s.status}`)}
      </Chip>
    </>
  );
}

function SampleCard({
  data,
  ctx,
  s,
  onOpen,
}: {
  data: AssessmentDataset;
  ctx: Ctx;
  s: SampleEntry;
  onOpen: (s: SampleEntry) => void;
}) {
  const { t } = ctx;
  const title = sampleTitle(ctx, s);
  const unavailable = s.status === 'ua';
  const cov = unavailable ? null : sampleCoverage(data, s);
  return (
    <li className={`${tstyles.card} ${rp.sc}`}>
      <div className={rp.sch}>
        <SampleChips ctx={ctx} s={s} />
      </div>
      <h3>{title}</h3>
      <dl className={rp.scm}>
        <div>
          <dt>{t('smp_ref')}</dt>
          <dd>
            <Ltr>{s.id}</Ltr>
          </dd>
        </div>
        <div>
          <dt>{t('th_scope')}</dt>
          <dd>{sampleScope(ctx, s)}</dd>
        </div>
        <div>
          <dt>{t('th_per')}</dt>
          <dd>{samplePeriod(ctx, s)}</dd>
        </div>
        <div>
          <dt>{t('th_cov')}</dt>
          <dd>{cov ? <Coverage ctx={ctx} cov={cov} /> : <span className={rp.na}>{t('nrec')}</span>}</dd>
        </div>
      </dl>
      {unavailable ? (
        <p className={rp.scu}>
          <TIcon name="lock" />
          {t('td_ai')}
        </p>
      ) : (
        <div className={rp.sca}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            aria-label={`${t('op_s')} — ${title}`}
            onClick={() => onOpen(s)}
          >
            <TIcon name="sliders" />
            {t('op_s')}
          </button>
        </div>
      )}
    </li>
  );
}

function Coverage({ ctx, cov }: { ctx: Ctx; cov: { n: number; pairs: number; pct: number | null } }) {
  return (
    <span>
      <Num>{pct(cov.pct)}</Num> · <Frac a={cov.pairs} b={cov.n} />{' '}
      <small className={rp.mut}>{ctx.t('th_pairs').toLowerCase()}</small>
    </span>
  );
}

function SampleTable({
  data,
  ctx,
  list,
  onOpen,
}: {
  data: AssessmentDataset;
  ctx: Ctx;
  list: SampleEntry[];
  onOpen: (s: SampleEntry) => void;
}) {
  const { t } = ctx;
  return (
    <div className={`${tstyles.card} ${rp.pad}`}>
      <div className={an.tw2} tabIndex={0} role="region" aria-label={t('ov_rec')}>
        <table className={an.tbl}>
          <caption>{t('ov_rec')}</caption>
          <thead>
            <tr>
              <th scope="col">{t('th_title')}</th>
              <th scope="col">{t('th_type')}</th>
              <th scope="col">{t('th_scope')}</th>
              <th scope="col">{t('th_per')}</th>
              <th scope="col">{t('th_cov')}</th>
              <th scope="col">{t('th_stat')}</th>
              <th scope="col">
                <span className={rp.sr}>{t('th_act')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {list.map((s) => {
              const cov = s.status === 'ua' ? null : sampleCoverage(data, s);
              const title = sampleTitle(ctx, s);
              return (
                <tr key={s.id}>
                  <th scope="row">
                    {title} <Ltr>{s.id}</Ltr>
                  </th>
                  <td>{t(`ty_${s.type}`)}</td>
                  <td>{sampleScope(ctx, s)}</td>
                  <td>{samplePeriod(ctx, s)}</td>
                  <td>
                    {cov ? <Coverage ctx={ctx} cov={cov} /> : <span className={rp.na}>{t('nrec')}</span>}
                  </td>
                  <td>
                    <SampleChips ctx={ctx} s={s} />
                  </td>
                  <td>
                    {s.status === 'ua' ? (
                      <span className={rp.na}>{t('ty_un')}</span>
                    ) : (
                      <button
                        type="button"
                        className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
                        aria-label={`${t('op_s')} — ${title}`}
                        onClick={() => onOpen(s)}
                      >
                        {t('op_s')}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
