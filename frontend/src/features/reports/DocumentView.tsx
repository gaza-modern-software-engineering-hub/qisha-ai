import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Logo, LOGO_SIZES } from '../../components/brand/Logo';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { GoConfig, InvalidScope, type Flags } from './ReportView';
import { analyse, periodLabel, reportTitle, scopeLabel } from './labels';
import { packBlocks, selectedSections } from './model';
import { buildSection, type Env } from './sections';
import { StateBox } from './shared';
import type { ReportConfig, SectionId } from './types';
import { Banner, Mini, rp, tstyles, useCtx, type Ctx } from './ui';

/** A4 at 96 dpi and the paper's own box model. Heights are measured in the browser; packing is pure (see model.ts). */
export const PAGE = { w: 794, h: 1123, padTop: 48, padBottom: 40, gap: 20 } as const;
const ZOOM = { min: 30, max: 150, step: 10 } as const;

interface Block {
  key: string;
  section: SectionId | null;
  node: ReactNode;
}

function buildBlocks(ids: SectionId[], env: Env, prefix: string): Block[] {
  const { t } = env.ctx;
  const out: Block[] = [];
  ids.forEach((id, i) => {
    const s = buildSection(id, env);
    out.push({
      key: `${id}-a`,
      section: id,
      node: (
        <section className={rp.ps} aria-labelledby={`${prefix}-${id}`}>
          <h3 id={`${prefix}-${id}`}>
            <span className={rp.sn}>{i + 1}</span>
            {t(`S_${id}`)}
          </h3>
          {s.pre}
          {s.legend}
          {s.chart}
        </section>
      ),
    });
    if (s.table)
      out.push({
        key: `${id}-t`,
        section: null,
        node: <div className={rp.ps}>{s.table}</div>,
      });
    if (s.foot) out.push({ key: `${id}-f`, section: null, node: <div className={rp.ps}>{s.foot}</div> });
  });
  return out;
}

function Cover({
  ctx,
  cfg,
  a,
  prefix,
}: {
  ctx: Ctx;
  cfg: ReportConfig;
  a: ReturnType<typeof analyse>;
  prefix: string;
}) {
  const { t } = ctx;
  const meta: [string, ReactNode][] = [
    [t('dc_ty'), t(`ty_${cfg.type}`)],
    [t('dc_scp'), scopeLabel(ctx, cfg)],
    [t('dc_per'), periodLabel(ctx, cfg.period)],
    [t('dc_lang'), t(cfg.language === 'ar' ? 'rl_ar' : 'rl_en')],
    [t('dc_date'), t('dc_datev')],
    [t('dc_ref'), t('dc_refv')],
  ];
  const missing = a.sum.agg.n - a.sum.agg.pairs;
  return (
    <div className={rp.cover}>
      <header className={rp.ph}>
        <Logo variant="light" width={LOGO_SIZES.sidebar} alt="QISHA" />
        <div className={rp.pht}>
          <span className={rp.eb}>{t('dc_eb')}</span>
          <span className={rp.inst}>{t('dc_inst')}</span>
        </div>
      </header>
      <h2 className={rp.dt}>{reportTitle(ctx, cfg)}</h2>
      <dl className={rp.dm}>
        {meta.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <p className={rp.dn}>
        <TIcon name="info" />
        {t('dc_s')}
      </p>
      {missing > 0 ? (
        <p className={rp.dn}>
          <TIcon name="warn" />
          {t('dc_pt')}
        </p>
      ) : null}
      <section className={rp.ps} aria-labelledby={`${prefix}-cov`}>
        <h3 id={`${prefix}-cov`}>{t('dc_t')}</h3>
        <Mini
          items={[
            { label: t('dc_en'), value: a.sum.enrolments },
            { label: t('dc_u'), value: a.sum.unique },
            { label: t('dc_pre'), value: a.sum.agg.withPre },
            { label: t('dc_post'), value: a.sum.agg.withPost },
            { label: t('dc_pair'), value: a.sum.agg.pairs },
            { label: t('dc_sk'), value: a.cov.scored },
          ]}
        />
      </section>
    </div>
  );
}

const Running = ({ ctx, cfg }: { ctx: Ctx; cfg: ReportConfig }) => (
  <header className={`${rp.ph} ${rp.slim}`}>
    <Logo variant="light" width={LOGO_SIZES.sidebar} alt="QISHA" />
    <span className={rp.rt}>{reportTitle(ctx, cfg)}</span>
  </header>
);

const Footer = ({ ctx, page, pages }: { ctx: Ctx; page: number; pages: number }) => (
  <footer className={rp.pf}>
    <span>{ctx.t('dc_f')}</span>
    <span>{ctx.t('dc_pg', { a: page, b: pages })}</span>
  </footer>
);

/**
 * The A4 document preview. The page is always light (also in Dark Mode). Pages are packed from measured block heights
 * in an off-screen copy; where heights are unknown (no layout engine) everything sits on one page. PDF export and printing
 * are not implemented: the controls are disabled with an explanation and nothing is generated, saved or downloaded.
 */
export function DocumentView({
  data,
  cfg,
  flags,
}: {
  data: AssessmentDataset;
  cfg: ReportConfig;
  flags: Flags;
}) {
  const ui = useCtx(data);
  const ctx = useCtx(data, cfg.language);
  const t = ui.t;
  const a = analyse(data, cfg);
  const ids = selectedSections(cfg);
  const env: Env = {
    data,
    es: a.es,
    cfg,
    ctx,
    forceInsufficient: flags.forceInsufficient,
    restricted: flags.restricted,
  };
  const key = JSON.stringify(cfg);
  const [blocks, measured] = useMemo(
    () =>
      a.issues.length || !a.es.length ? [[], []] : [buildBlocks(ids, env, 'pd'), buildBlocks(ids, env, 'pm')],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, key, flags.forceInsufficient, flags.restricted, ctx.lang],
  );

  const measRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [pages, setPages] = useState<number[][]>([[...blocks.keys()]]);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState<'fit' | number>('fit');
  const [fitPct, setFitPct] = useState(100);
  const [status, setStatus] = useState('');

  // Measure every block, the first-page header, the running header and the footer in the off-screen copy.
  useLayoutEffect(() => {
    const measure = () => {
      const root = measRef.current;
      if (!root) return;
      const h = (sel: string) => root.querySelector<HTMLElement>(sel)?.offsetHeight ?? 0;
      const first = h('[data-m="cover"]');
      const rest = h('[data-m="running"]');
      const foot = h('[data-m="foot"]');
      const heights = blocks.map(
        (_, i) => root.querySelector<HTMLElement>(`[data-m="b${i}"]`)?.offsetHeight ?? 0,
      );
      const capacity = PAGE.h - PAGE.padTop - PAGE.padBottom - foot - PAGE.gap;
      setPages(
        packBlocks(heights, {
          first: first + PAGE.gap,
          rest: rest + PAGE.gap,
          capacity,
          gap: PAGE.gap,
        }),
      );
    };
    measure();
    void document.fonts?.ready.then(measure);
    // The logo's height is known only once it has loaded.
    const root = measRef.current;
    root?.addEventListener('load', measure, true);
    return () => root?.removeEventListener('load', measure, true);
  }, [blocks]);

  const total = Math.max(1, pages.length);
  const cur = Math.min(page, total);

  // Fit width follows the stage; manual zoom does not.
  useEffect(() => {
    const el = stageRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      const cs = getComputedStyle(el);
      const pad = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
      const w = el.clientWidth - pad;
      setFitPct(Math.max(10, Math.min(100, Math.floor((w / PAGE.w) * 100))));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const pctNow = zoom === 'fit' ? fitPct : zoom;
  const setManual = (n: number) => setZoom(Math.max(ZOOM.min, Math.min(ZOOM.max, n)));

  if (a.issues.length) return <InvalidScope ctx={ui} issues={a.issues} />;
  if (ids.length === 0)
    return (
      <div className={rp.wrap}>
        <StateBox kind="nd" title={t('dcns_t')} body={t('dcns_s')} />
        <GoConfig ctx={ui} />
      </div>
    );
  if (!a.es.length)
    return (
      <div className={rp.wrap}>
        <StateBox kind="nd" title={t('st_nr2_t')} body={t('st_nr2_s')} />
        <GoConfig ctx={ui} />
      </div>
    );

  const here = pages[cur - 1] ?? [];
  const sectionPage = (id: SectionId): number => {
    const bi = blocks.findIndex((b) => b.section === id);
    return Math.max(1, pages.findIndex((p) => p.includes(bi)) + 1);
  };
  const jumpTo = (id: string) => {
    if (!id) return;
    const p = sectionPage(id as SectionId);
    setPage(p);
    setStatus(t('nav_to', { x: t(`S_${id}`) }));
  };
  const go = (n: number) => {
    const next = Math.max(1, Math.min(total, n));
    setPage(next);
    setStatus(t('dc_pg', { a: next, b: total }));
  };
  const disabledClick = (e: React.MouseEvent) => e.preventDefault();

  return (
    <div className={rp.wrap}>
      <section className={`${tstyles.card} ${rp.pad} ${rp.dctl}`} aria-label={t('dc_ctrl')}>
        <p className={rp.docnote}>
          <span>
            <TIcon name="eye" />
            {t('dc_doc')}
          </span>
          <small>{t('dc_doc_s')}</small>
        </p>
        <div className={rp.dcr} role="group" aria-label={t('dc_ui')}>
          <div className={rp.grp} role="group" aria-label={t('dc_nav_p')}>
            <button
              type="button"
              className={rp.ib}
              aria-label={t('dc_prev')}
              aria-disabled={cur <= 1 || undefined}
              onClick={() => {
                if (!(cur <= 1)) go(cur - 1);
              }}
            >
              <TIcon name="chev" className={rp.flip} />
            </button>
            <span className={rp.pgi}>{t('dc_pg', { a: cur, b: total })}</span>
            <button
              type="button"
              className={rp.ib}
              aria-label={t('dc_next')}
              aria-disabled={cur >= total || undefined}
              onClick={() => {
                if (!(cur >= total)) go(cur + 1);
              }}
            >
              <TIcon name="chevr" className={rp.flip} />
            </button>
          </div>
          <div className={rp.jn}>
            <label className={rp.lb} htmlFor="rp-jump">
              {t('dc_nav')}
            </label>
            <span className={tstyles.qSel}>
              <select id="rp-jump" value="" onChange={(e) => jumpTo(e.target.value)}>
                <option value="">{t('dc_nav')}…</option>
                {ids.map((id) => (
                  <option key={id} value={id}>
                    {t(`S_${id}`)}
                  </option>
                ))}
              </select>
            </span>
          </div>
          <div className={rp.grp} role="group" aria-label={t('dc_zg')}>
            <button
              type="button"
              className={rp.ib}
              aria-label={t('dc_zo')}
              aria-disabled={pctNow <= ZOOM.min || undefined}
              onClick={() => {
                if (pctNow > ZOOM.min) setManual(pctNow - ZOOM.step);
              }}
            >
              <TIcon name="minus" />
            </button>
            <span className={rp.pgi}>{t('dc_z', { n: pctNow })}</span>
            <button
              type="button"
              className={rp.ib}
              aria-label={t('dc_zi')}
              aria-disabled={pctNow >= ZOOM.max || undefined}
              onClick={() => {
                if (pctNow < ZOOM.max) setManual(pctNow + ZOOM.step);
              }}
            >
              <span aria-hidden="true" style={{ fontSize: 20, fontWeight: 700, lineHeight: 1 }}>
                +
              </span>
            </button>
          </div>
          <div className={rp.grp} role="group" aria-label={t('dc_zp')}>
            <button
              type="button"
              className={rp.pre}
              aria-pressed={zoom === 'fit'}
              onClick={() => setZoom('fit')}
            >
              {t('dc_fit')}
            </button>
            {[60, 100].map((n) => (
              <button
                key={n}
                type="button"
                className={rp.pre}
                aria-pressed={zoom === n}
                onClick={() => setManual(n)}
              >
                {n}%
              </button>
            ))}
          </div>
          <div className={`${rp.grp} ${rp.ex}`}>
            {(['dc_pdf', 'dc_print'] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
                aria-disabled="true"
                aria-describedby="rp-off"
                onClick={disabledClick}
              >
                <TIcon name="lock" />
                {t(k)}
              </button>
            ))}
          </div>
        </div>
        <p id="rp-off" className={rp.pdfd}>
          {t('dc_off')} {t('dc_off_t')}
        </p>
        <p className={rp.hint}>{t('dc_hint')}</p>
        {flags.restricted ? (
          <Banner tone="lock" icon="lock" title={t('rs_ban')}>
            {t('dc_rs')}
          </Banner>
        ) : null}
        <p className={rp.sr} role="status" aria-live="polite">
          {status}
        </p>
      </section>

      <div
        ref={stageRef}
        className={rp.stage}
        tabIndex={0}
        role="region"
        aria-label={t('dc_doc')}
        lang={cfg.language}
        dir={cfg.language === 'ar' ? 'rtl' : 'ltr'}
      >
        <article
          className={rp.pg}
          style={{ ['--z' as string]: pctNow / 100 }}
          aria-label={`${reportTitle(ctx, cfg)} — ${t('dc_pg', { a: cur, b: total })}`}
        >
          {cur === 1 ? <Cover ctx={ctx} cfg={cfg} a={a} prefix="pd" /> : <Running ctx={ctx} cfg={cfg} />}
          {here.map((i) => (
            <div key={blocks[i].key}>{blocks[i].node}</div>
          ))}
          <Footer ctx={ctx} page={cur} pages={total} />
        </article>
      </div>

      {/* Off-screen copy used only to measure block heights. Inert and hidden from assistive technology. */}
      <div
        ref={measRef}
        className={`${rp.pg} ${rp.meas}`}
        aria-hidden="true"
        inert
        lang={cfg.language}
        dir={cfg.language === 'ar' ? 'rtl' : 'ltr'}
      >
        <div data-m="cover">
          <Cover ctx={ctx} cfg={cfg} a={a} prefix="pm" />
        </div>
        <div data-m="running">
          <Running ctx={ctx} cfg={cfg} />
        </div>
        <div data-m="foot">
          <Footer ctx={ctx} page={1} pages={1} />
        </div>
        {measured.map((b, i) => (
          <div key={b.key} data-m={`b${i}`}>
            {b.node}
          </div>
        ))}
      </div>
    </div>
  );
}
