import { Link } from 'react-router';
import { fmt1, MIN_PAIRS } from '../analytics/metrics';
import { StateBox } from './shared';
import { TIcon } from '../../components/icons/TIcon';
import { COHORT_ORDER, THEME_KEYS, THEME_MENTIONS, illustrativeShape } from './fixtures/syntheticInsights';
import { INSIGHTS } from './fixtures/syntheticInsights';
import { AiFilterBar } from './filters';
import {
  cohortStat,
  cohortsInScope,
  hasEnoughRecords,
  dataReadiness,
  filterInsights,
  interleave,
  lowestSkill,
} from './model';
import { componentStatus, gateFor, GATE_ICON, TOTAL_COMPONENTS, VERIFIED_COMPONENTS } from './status';
import { useReviews } from './store';
import { aiPaths } from './paths';
import type { AiViewProps, Insight } from './types';
import {
  AiCard,
  Bullets,
  Gate,
  Ribbon,
  ReviewChip,
  SimBanner,
  StatusChip,
  StatusValue,
  TypeChip,
  ai,
  an,
  cssVars,
  insightRoute,
  tstyles,
  useAi,
  useInsightText,
} from './ui';

export function pickSearch(search: string, key: 'pc' | 'xc' | 'th' | 'open', value: string): string {
  const p = new URLSearchParams(search);
  p.set(key, value);
  return p.toString();
}

/** Where "View details" of an insight leads, carrying the picked cohort / insight / theme with it. */
export function pickTarget(i: Insight, search: string): { pathname: string; search: string } {
  const view = insightRoute[i.ty];
  const key = view === 'predictive' ? 'pc' : view === 'nlp' ? 'th' : 'open';
  const value = view === 'predictive' ? i.c : view === 'nlp' ? (i.th ?? '') : i.id;
  return { pathname: aiPaths[view], search: value ? pickSearch(search, key, value) : search };
}

function MiniViz({ i, data }: { i: Insight; data: AiViewProps['data'] }) {
  const t = useAi();
  if (i.ty === 'pred' && !hasEnoughRecords(data, i.c))
    return (
      <div className={ai.wh}>
        <TIcon name="dash2" />
        <span>{t('g_ins_t')}</span>
      </div>
    );
  if (i.ty === 'pred') {
    const w = illustrativeShape(i.c);
    const mx = Math.max(...w);
    return (
      <div className={ai.mv} aria-hidden="true">
        {w.map((v, k) => (
          <i key={k} style={cssVars({ '--h': `${Math.round((v / mx) * 100)}%` })} />
        ))}
      </div>
    );
  }
  if (i.ty === 'nlp') {
    const ci = COHORT_ORDER.indexOf(i.c);
    return (
      <div className={ai.mh} aria-hidden="true">
        {THEME_KEYS.slice(0, 4).map((k) => (
          <i key={k} style={cssVars({ '--w': `${Math.max(8, (THEME_MENTIONS[k][ci] / 2) * 100)}%` })} />
        ))}
      </div>
    );
  }
  return <RecEvidenceLine i={i} data={data} t={t} />;
}

/** Supporting descriptive evidence for a recommendation (counts from the synthetic records, never a model output). */
export function useRecEvidence(data: AiViewProps['data']) {
  const t = useAi();
  const { nm } = useInsightText(data);
  return (i: Insight): string[] => {
    const s = cohortStat(data, i.c);
    let a: string;
    if (i.k === 'skill') {
      const b = lowestSkill(data, i.c);
      a = b ? t('ev_lo', { s: nm.skill(b.k), v: fmt1(b.v), n: b.n }) : '—';
    } else if (i.k === 'await') a = t('ev_aw', { a: s.only, count: s.n });
    else if (i.k === 'theme') a = t('ev_th', { count: THEME_MENTIONS.pace[COHORT_ORDER.indexOf(i.c)] });
    else a = t('ev_nz', { count: s.n });
    return [a, t('ev_sc')];
  };
}

function RecEvidenceLine({
  i,
  data,
}: {
  i: Insight;
  data: AiViewProps['data'];
  t: ReturnType<typeof useAi>;
}) {
  const ev = useRecEvidence(data);
  return (
    <div className={ai.mr}>
      <span>
        <TIcon name="bulb" />
        {ev(i)[0]}
      </span>
    </div>
  );
}

export function OverviewView({ data, sim, filters, search, onFilter, onReset, onBack }: AiViewProps) {
  const t = useAi();
  const reviews = useReviews();
  const text = useInsightText(data);
  const status = (i: Insight) => reviews.review(i.id, i.rs);
  const scope = cohortsInScope(data, filters);
  const titleOf = (i: Insight) => text.title(i, i.k === 'skill' ? lowestSkill(data, i.c)?.k : undefined);
  const vs = filterInsights(
    INSIGHTS,
    scope,
    filters,
    status,
    (i) => `${titleOf(i)} ${text.ctx(i)} ${i.id} ${t(`ty_${i.ty}`)}`,
  );
  const shown = interleave(vs).slice(0, 6);
  const needs = vs.filter((i) => status(i) === 'needs');
  const dr = dataReadiness(data);
  const pred = componentStatus(sim, 'pred');
  const nlp = componentStatus(sim, 'nlp');

  const layers: { k: string; icon: string; comp: 'pred' | 'nlp' | 'recs' | null }[] = [
    { k: 'ly1', icon: 'layers', comp: null },
    { k: 'ly2', icon: 'trend', comp: 'pred' },
    { k: 'ly3', icon: 'chat', comp: 'nlp' },
    { k: 'ly4', icon: 'bulb', comp: 'recs' },
  ];

  const target = (i: Insight) => (i.ty === 'rec' ? 'recs' : i.ty);

  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <AiFilterBar
        data={data}
        filters={filters}
        onChange={onFilter}
        onReset={onReset}
        opts={{ type: true, rs: true, count: vs.length }}
      />
      <AiCard className={ai.lyc} title={t('lay_t')} sub={t('lay_s')}>
        <ol className={ai.ly}>
          {layers.map((l, n) => (
            <li key={l.k} className={l.comp ? undefined : ai.base}>
              <span className={ai.no}>{n + 1}</span>
              <span className={ai.lic}>
                <TIcon name={l.icon} />
              </span>
              <b>{t(l.k)}</b>
              <p>{t(`${l.k}d`)}</p>
              {l.comp ? (
                <StatusChip kind={componentStatus(sim, l.comp)} />
              ) : (
                <span className={`${ai.st} ${ai.s_sep}`} tabIndex={0} role="img" aria-label={t(`${l.k}s`)}>
                  <TIcon name="check" />
                  <span>{t(`${l.k}s`)}</span>
                </span>
              )}
            </li>
          ))}
        </ol>
      </AiCard>

      <div className={ai.kp4} role="list">
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <span className={tstyles.ki}>
            <TIcon name="shield" />
          </span>
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('k_rd')}</div>
            <div className={tstyles.kv2}>
              <bdi dir="ltr">
                {VERIFIED_COMPONENTS} / {TOTAL_COMPONENTS}
              </bdi>
            </div>
            <div className={tstyles.ks2}>{t('k_rd_s')}</div>
          </div>
        </div>
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <span className={tstyles.ki}>
            <TIcon name="trend" />
          </span>
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('k_pm')}</div>
            <div className={tstyles.kv2}>
              <StatusValue kind={pred} />
            </div>
            <div className={tstyles.ks2}>{t(`sd_${pred}`)}</div>
          </div>
        </div>
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <span className={tstyles.ki}>
            <TIcon name="chat" />
          </span>
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('k_nm')}</div>
            <div className={tstyles.kv2}>
              <StatusValue kind={nlp} />
            </div>
            <div className={tstyles.ks2}>{t(`sd_${nlp}`)}</div>
          </div>
        </div>
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <span className={tstyles.ki}>
            <TIcon name="layers" />
          </span>
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('k_dr')}</div>
            <div className={tstyles.kv2}>
              <span className={tstyles.num}>{dr.p}%</span>
            </div>
            <div className={tstyles.ks2}>
              {t('k_dr_s', { a: dr.a, count: dr.b })} · {t('k_dr_n')}
            </div>
            <div className={ai.bar} role="img" aria-label={`${dr.p}%`} style={cssVars({ '--v': `${dr.p}%` })}>
              <i />
            </div>
          </div>
        </div>
      </div>

      <div className={ai.sech}>
        <div className={an.ct}>
          <div>
            <h2 id="ai-h-ii">{t('ov_i')}</h2>
            <p>{t('ov_i_s')}</p>
          </div>
          <Ribbon />
        </div>
      </div>

      {!shown.length ? (
        <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={onReset} />
      ) : (
        <div className={ai.g2}>
          <section className={ai.sec} aria-labelledby="ai-h-ii">
            <div className={ai.ig}>
              {shown.map((i) => {
                const g = gateFor(sim, target(i) as 'pred' | 'nlp' | 'recs');
                const withheld = !!g && (i.ty !== 'rec' || g === 'g_mu');
                const tid = `ai-ic-${i.id}`;
                return (
                  <article
                    key={i.id}
                    className={`${tstyles.card} ${ai.ic} ${withheld ? ai.un : ''}`}
                    aria-labelledby={tid}
                  >
                    <div className={ai.ich}>
                      <TypeChip ty={i.ty} />
                      {withheld ? null : <Ribbon />}
                    </div>
                    <h3 id={tid}>{titleOf(i)}</h3>
                    <p className={ai.sub}>{text.ctx(i)}</p>
                    {withheld && g ? (
                      <div className={ai.wh}>
                        <TIcon name={GATE_ICON[g]} />
                        <span>{t(`${g}_t`)}</span>
                      </div>
                    ) : (
                      <MiniViz i={i} data={data} />
                    )}
                    <div className={ai.icf}>
                      <ReviewChip r={status(i)} />
                      <span className={ai.bb}>
                        <Link className={ai.btn} to={pickTarget(i, search)}>
                          {t('viewd')}
                          <TIcon name="arrow" className={ai.flip} />
                        </Link>
                      </span>
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
          <section className={`${tstyles.card} ${an.card2}`} aria-labelledby="ai-h-rv">
            <div className={an.ct}>
              <div>
                <h2 id="ai-h-rv">
                  {t('ov_rv')} <span className={an.nb}>{needs.length}</span>
                </h2>
                <p>{t('ov_rv_s')}</p>
              </div>
            </div>
            {needs.length ? (
              <ul className={ai.rl}>
                {needs.slice(0, 5).map((i) => (
                  <li key={i.id}>
                    <span className={ai.rt}>
                      <TypeChip ty={i.ty} />
                      <b>{titleOf(i)}</b>
                      <small>{text.ctx(i)}</small>
                    </span>
                    <Link
                      className={ai.btn}
                      to={pickTarget(i, search)}
                      aria-label={`${t('open')}: ${titleOf(i)}`}
                    >
                      {t('open')}
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className={ai.mut}>{t('ov_rv0')}</p>
            )}
            {needs.length > 5 ? (
              <p className={ai.mut}>
                +{needs.length - 5} · {t('ov_rv')}
              </p>
            ) : null}
          </section>
        </div>
      )}

      <div className={ai.g2e}>
        <AiCard title={t('ov_un')} sub={t('ov_un_s')}>
          <div className={ai.ung}>
            <div className={ai.und}>
              <span className={ai.u}>
                <TIcon name="slash" />
              </span>
              <b>{t('un_p')}</b>
              <p>{t('un_pd')}</p>
              <StatusChip kind={pred} />
            </div>
            <div className={ai.und}>
              <span className={ai.u}>
                <TIcon name="slash" />
              </span>
              <b>{t('un_n')}</b>
              <p>{t('un_nd')}</p>
              <StatusChip kind={nlp} />
            </div>
          </div>
        </AiCard>
        <AiCard title={t('ov_lm')}>
          <Bullets keys={['lm1', 'lm2', 'lm3', 'lm4']} values={{ min: MIN_PAIRS }} />
          <p className={ai.mut}>
            {t('ds_ok')}: ≥ {MIN_PAIRS}
          </p>
        </AiCard>
      </div>
    </div>
  );
}

export { Gate };
