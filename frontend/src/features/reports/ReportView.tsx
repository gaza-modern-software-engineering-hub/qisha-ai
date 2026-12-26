import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { isInsufficient, selectedSections } from './model';
import { analyse, periodLabel, reportTitle, scopeLabel, type Analysis } from './labels';
import { rpPaths } from './paths';
import { buildSection } from './sections';
import { ChartCard, StateBox, fmt } from './shared';
import type { GapBasis, ReportConfig, ReportView as View } from './types';
import { Banner, Frac, Num, cssVars, pct, rp, tstyles, useCtx, type Ctx } from './ui';

export interface Flags {
  forceInsufficient?: boolean;
  restricted?: boolean;
}

/** Reasons why a configuration cannot be previewed. Shown instead of a report; nothing is silently replaced. */
export function InvalidScope({ ctx, issues }: { ctx: Ctx; issues: Analysis['issues'] }) {
  const { t } = ctx;
  if (issues.some((i) => i.code === 'type_unavailable'))
    return (
      <div className={rp.wrap}>
        <StateBox kind="nd" title={t('ai_u_t')} body={t('ai_u_s')} />
        <GoConfig ctx={ctx} />
      </div>
    );
  return (
    <div className={rp.wrap}>
      <section className={`${tstyles.card} ${rp.pad}`} role="alert">
        <b>{t('er_sum')}</b>
        <ul className={rp.ers}>
          {issues.map((i) => (
            <li key={`${i.field}-${i.code}`}>{t(`er_${i.code}`)}</li>
          ))}
        </ul>
      </section>
      <GoConfig ctx={ctx} />
    </div>
  );
}

export function GoConfig({ ctx }: { ctx: Ctx }) {
  return (
    <div>
      <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={rpPaths.config}>
        <TIcon name="sliders" />
        {ctx.t('tocfg')}
      </Link>
    </div>
  );
}

/** The scope the report is built from, with the way back to the configuration and on to the document. */
export function ScopeBar({ ctx, cfg, sections }: { ctx: Ctx; cfg: ReportConfig; sections: number }) {
  const { t } = ctx;
  const rows: [string, ReactNode][] = [
    [t('th_type'), t(`ty_${cfg.type}`)],
    [t('mb_scope'), scopeLabel(ctx, cfg)],
    [t('mb_per'), periodLabel(ctx, cfg.period)],
    [t('mb_ln'), t(cfg.language === 'ar' ? 'rl_ar' : 'rl_en')],
    [t('mb_sec'), t('pl_sec', { count: sections })],
  ];
  return (
    <section className={`${tstyles.card} ${rp.sb}`} aria-label={t('mb_scope')}>
      <dl className={rp.sbd}>
        <div>
          <dt>{t('fl_title')}</dt>
          <dd className={rp.ttl}>{reportTitle(ctx, cfg)}</dd>
        </div>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <div className={rp.sba}>
        <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={rpPaths.config}>
          <TIcon name="sliders" />
          {t('mb_cfg')}
        </Link>
        <Link className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`} to={rpPaths.document}>
          <TIcon name="book" />
          {t('mb_doc')}
        </Link>
      </div>
    </section>
  );
}

function Kpis({ ctx, a, force }: { ctx: Ctx; a: Analysis; force?: boolean }) {
  const { t } = ctx;
  const { agg, unique, programs, enrolments } = a.sum;
  const insufficient = isInsufficient(agg, force);
  const items: { icon: string; label: string; value: ReactNode; sub: ReactNode; bar: number | null }[] = [
    {
      icon: 'participants',
      label: t('dc_u'),
      value: unique,
      sub: `${t('pl_enr', { count: enrolments })} · ${t('pl_prog', { count: programs })}`,
      bar: null,
    },
    {
      icon: 'assessments',
      label: t('dc_pre'),
      value: pct(agg.preCoverage),
      sub: <Frac a={agg.withPre} b={agg.n} />,
      bar: agg.preCoverage,
    },
    {
      icon: 'layers',
      label: t('th_cov'),
      value: pct(agg.pairedCoverage),
      sub: <Frac a={agg.pairs} b={agg.n} />,
      bar: agg.pairedCoverage,
    },
    {
      icon: 'pulse',
      label: t('pa_avg'),
      value:
        agg.pairs && !insufficient && agg.change !== null ? (
          <>
            {fmt(agg.change) > 0 ? '+' : ''}
            {fmt(agg.change)}
            <small>{t('pts_unit')}</small>
          </>
        ) : (
          <span className={rp.kvNote}>{t('ins_h').split(':')[0]}</span>
        ),
      sub: agg.pairs === 0 ? t('np0') : t('np', { count: agg.pairs }),
      bar: null,
    },
    {
      icon: 'target',
      label: t('th_pg'),
      value: agg.progressAvg === null ? '—' : `${Math.round(agg.progressAvg)}%`,
      sub: (
        <>
          {t('pg_f')}: <Frac a={agg.finished} b={agg.n} />
        </>
      ),
      bar: agg.progressAvg === null ? null : Math.round(agg.progressAvg),
    },
  ];
  return (
    <div className={rp.kp} role="list">
      {items.map((k) => (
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
  );
}

/**
 * One report screen. The three screens (training, skills, institutional) render the SAME configured sections; they differ
 * only in the lead banners and key figures. Everything is derived from the synthetic dataset by the pure model.
 */
export function ReportView({
  data,
  cfg,
  kind,
  flags,
  onGap,
  partial,
}: {
  data: AssessmentDataset;
  cfg: ReportConfig;
  kind: Exclude<View, 'overview' | 'config' | 'document'>;
  flags: Flags;
  onGap: (patch: { gapReference?: number; gapBasis?: GapBasis }) => void;
  /** The simulated partial state: the banner is shown even when every enrolment is complete. */
  partial?: boolean;
}) {
  const ctx = useCtx(data);
  const { t } = ctx;
  const a = analyse(data, cfg);
  const [jumped, setJumped] = useState('');

  if (a.issues.length) return <InvalidScope ctx={ctx} issues={a.issues} />;
  const ids = selectedSections(cfg);
  if (!a.es.length)
    return (
      <div className={rp.wrap}>
        <ScopeBar ctx={ctx} cfg={cfg} sections={ids.length} />
        <StateBox kind="nd" title={t('st_nr2_t')} body={t('st_nr2_s')} />
        <GoConfig ctx={ctx} />
      </div>
    );

  const missing = a.sum.agg.n - a.sum.agg.pairs;
  const jump = (id: string, label: string) => {
    const el = document.getElementById(`rs-${id}`);
    el?.scrollIntoView?.({ block: 'start' });
    el?.focus({ preventScroll: true });
    setJumped(t('jmp', { x: label }));
  };
  const env = {
    data,
    es: a.es,
    cfg,
    ctx,
    forceInsufficient: flags.forceInsufficient,
    restricted: flags.restricted,
    gap: {
      onReference: (v: number) => onGap({ gapReference: v }),
      onBasis: (b: GapBasis) => onGap({ gapBasis: b }),
    },
  };

  return (
    <div className={rp.wrap}>
      <ScopeBar ctx={ctx} cfg={cfg} sections={ids.length} />
      {flags.restricted ? (
        <Banner tone="lock" icon="lock" title={t('st_rs_t')}>
          {t('st_rs_s')}
        </Banner>
      ) : null}
      {missing > 0 || partial ? (
        <Banner tone="warn" icon="warn" title={t('st_pt_t')}>
          {t('st_pt_s')} ({t('dc_pair')}: <Num>{a.sum.agg.pairs}</Num> / <Num>{a.sum.agg.n}</Num>)
        </Banner>
      ) : null}
      {kind === 'institution' ? (
        <Banner icon="shield" title={t('pillB')}>
          {t('inst_note')}
        </Banner>
      ) : null}
      {kind === 'skills' ? <Banner icon="info" title={t('pa2_n')} /> : null}
      {kind !== 'skills' ? <Kpis ctx={ctx} a={a} force={flags.forceInsufficient} /> : null}
      <nav className={rp.secnav} aria-label={t('dc_nav')}>
        {ids.map((id) => (
          <button key={id} type="button" onClick={() => jump(id, t(`S_${id}`))}>
            {t(`S_${id}`)}
          </button>
        ))}
      </nav>
      <p className={rp.sr} role="status" aria-live="polite">
        {jumped}
      </p>
      {ids.map((id) => {
        const s = buildSection(id, env);
        return (
          <div key={id} id={`rs-${id}`} className={rp.anchor} tabIndex={-1}>
            <ChartCard
              title={t(`S_${id}`)}
              sub={t(`SD_${id}`)}
              legend={s.legend}
              chart={
                <>
                  {s.pre}
                  {s.chart}
                </>
              }
              table={
                s.table ? (
                  <>
                    {s.pre}
                    {s.table}
                  </>
                ) : undefined
              }
              foot={s.foot}
            />
          </div>
        );
      })}
    </div>
  );
}
