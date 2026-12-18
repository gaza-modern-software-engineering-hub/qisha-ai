import { StateBox } from './shared';
import { TIcon } from '../../components/icons/TIcon';
import {
  COHORT_ORDER,
  FEEDBACK,
  MIN_TEXTS,
  TEXT_COUNTS,
  THEME_KEYS,
  THEME_MENTIONS,
} from './fixtures/syntheticInsights';
import { AiFilterBar } from './filters';
import { cohortStat, cohortsInScope } from './model';
import { componentStatus, gateFor } from './status';
import { useReviews } from './store';
import type { AiViewProps, ThemeKey } from './types';
import {
  AiCard,
  AltCard,
  Gate,
  Note,
  ReviewActions,
  Ribbon,
  SimBanner,
  StatusChip,
  THEME_ICON,
  ai,
  an,
  cssVars,
  tipAttr,
  tstyles,
  useAi,
  useAnNames,
} from './ui';

export function NlpView({ data, sim, filters, selection, onFilter, onSelect, onReset, onBack }: AiViewProps) {
  const t = useAi();
  const nm = useAnNames(data);
  const reviews = useReviews();
  const gate = gateFor(sim, 'nlp');
  const scope = cohortsInScope(data, filters);
  const withText = scope.filter((c) => TEXT_COUNTS[c] > 0);
  const enough = scope.filter((c) => TEXT_COUNTS[c] >= MIN_TEXTS);
  const total = scope.reduce((s, c) => s + TEXT_COUNTS[c], 0);
  const enrolled = scope.reduce((s, c) => s + cohortStat(data, c).n, 0);
  const q = filters.q.trim().toLowerCase();

  const mentions = (k: ThemeKey) =>
    enough.reduce((s, c) => s + THEME_MENTIONS[k][COHORT_ORDER.indexOf(c)], 0);
  const themes = THEME_KEYS.map((k) => ({ k, n: mentions(k) })).filter(
    (x) => !q || t(`th_${x.k}`).toLowerCase().includes(q),
  );
  const maxN = Math.max(1, ...themes.map((x) => x.n));
  const theme = (THEME_KEYS as readonly string[]).includes(selection.th) ? (selection.th as ThemeKey) : null;
  const examples = FEEDBACK.filter(
    (f) =>
      enough.includes(f.c) &&
      (!theme || f.th === theme) &&
      (filters.lang === 'all' || f.lg === filters.lang) &&
      (!q || f.tx.toLowerCase().includes(q)),
  );

  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <AiFilterBar
        data={data}
        filters={filters}
        onChange={onFilter}
        onReset={onReset}
        opts={{ lang: true }}
      />
      <Note icon="chat">{t('nl_h')}</Note>

      <AiCard
        title={t('nl_cap')}
        sub={t('nl_cap_s')}
        right={<StatusChip kind={componentStatus(sim, 'nlp')} />}
      >
        <ul className={ai.cp}>
          {(['cp1', 'cp2', 'cp3', 'cp4', 'cp5'] as const).map((k) => (
            <li key={k}>
              <TIcon name="chat" />
              {t(k)}
              <span className={ai.pp}>{t('prop')}</span>
            </li>
          ))}
        </ul>
      </AiCard>

      <div className={ai.kp3} role="list">
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('nl_k1')}</div>
            <div className={tstyles.kv2}>
              <span className={tstyles.num}>{total}</span>
            </div>
            <div className={tstyles.ks2}>{t('nl_k1s', { count: enrolled })}</div>
          </div>
        </div>
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('nl_k2')}</div>
            <div className={tstyles.kv2}>
              <span className={tstyles.num}>{enough.length}</span>
            </div>
            <div className={tstyles.ks2}>{t('nl_k2s', { a: enough.length, b: scope.length })}</div>
          </div>
        </div>
        <div className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
          <div className={ai.kb}>
            <div className={tstyles.kl}>{t('nl_k3')}</div>
            <div className={tstyles.kv2}>
              <StatusChip kind="notconf" />
            </div>
            <div className={tstyles.ks2}>{t('nl_k3s')}</div>
          </div>
        </div>
      </div>

      {!scope.length ? (
        <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={onReset} />
      ) : !withText.length ? (
        <StateBox kind="nd" title={t('nl_none')} body={t('nl_none_s')} />
      ) : gate ? (
        <Gate k={gate} onBack={onBack} />
      ) : (
        <>
          <div className={ai.g2}>
            <AltCard
              title={t('th_t')}
              sub={t('th_s')}
              right={<Ribbon />}
              chart={
                <div className={ai.thw}>
                  {themes.map((x) => (
                    <button
                      key={x.k}
                      type="button"
                      className={ai.thr}
                      aria-pressed={theme === x.k}
                      onClick={() => onSelect({ th: theme === x.k ? '' : x.k })}
                      data-tt={tipAttr(t(`th_${x.k}`), [[t('th_men'), x.n]], t('synf'))}
                    >
                      <span className={ai.t}>
                        <span>
                          <TIcon name={THEME_ICON[x.k]} />
                          {t(`th_${x.k}`)}
                        </span>
                        <b className={tstyles.num}>{t('th_c', { count: x.n })}</b>
                      </span>
                      <span className={ai.trk}>
                        <i style={cssVars({ '--w': `${Math.round((x.n / maxN) * 100)}%` })} />
                      </span>
                    </button>
                  ))}
                </div>
              }
              table={
                <div className={an.tw2} tabIndex={0} role="region" aria-label={t('th_t')}>
                  <table className={an.tbl}>
                    <thead>
                      <tr>
                        <th scope="col">{t('th_t')}</th>
                        <th scope="col">{t('th_men')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {themes.map((x) => (
                        <tr key={x.k}>
                          <th scope="row">{t(`th_${x.k}`)}</th>
                          <td>
                            <bdi dir="ltr">{x.n}</bdi>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              }
            />
            <aside className={`${ai.col} ${ai.side}`}>
              <AiCard title={t('th_dt')}>
                {theme ? (
                  <>
                    <h3 className={ai.h3}>
                      {t(`th_${theme}`)} ·{' '}
                      <span className={tstyles.num}>{t('th_c', { count: mentions(theme) })}</span>
                    </h3>
                    <p className={ai.mut}>{t('th_rv_s')}</p>
                    {/* A theme spans cohorts, so its review never changes a cohort-level insight. */}
                    <ReviewActions
                      status={reviews.theme(theme)}
                      onChange={(v) => reviews.setThemeReview(theme, v)}
                      label={t('th_rv')}
                      idPrefix={`th-${theme}`}
                    />
                  </>
                ) : (
                  <p className={ai.mut}>{t('th_pick')}</p>
                )}
              </AiCard>
            </aside>
          </div>

          <AltCard
            title={t('av_t')}
            sub={t('av_s', { min: MIN_TEXTS })}
            chart={
              <div className={ai.mts}>
                {scope.map((c) => {
                  const n = TEXT_COUNTS[c];
                  const ok = n >= MIN_TEXTS;
                  return (
                    <div key={c} className={ai.mt}>
                      <span className={ai.t}>
                        <span>{nm.cohort(c)}</span>
                        <b className={tstyles.num}>
                          {n} / {cohortStat(data, c).n}
                        </b>
                      </span>
                      <span className={ai.trk}>
                        <i
                          style={cssVars({
                            '--w': `${Math.min(100, Math.round((n / Math.max(1, cohortStat(data, c).n)) * 100))}%`,
                          })}
                        />
                      </span>
                      <small className={ai.mut}>{n === 0 ? t('av_no') : ok ? t('av_ok') : t('av_lo')}</small>
                    </div>
                  );
                })}
              </div>
            }
            table={
              <div className={an.tw2} tabIndex={0} role="region" aria-label={t('av_t')}>
                <table className={an.tbl}>
                  <thead>
                    <tr>
                      <th scope="col">{t('av_c')}</th>
                      <th scope="col">{t('av_tx')}</th>
                      <th scope="col">{t('av_en')}</th>
                      <th scope="col">{t('av_st')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {scope.map((c) => (
                      <tr key={c}>
                        <th scope="row">{nm.cohort(c)}</th>
                        <td>{TEXT_COUNTS[c]}</td>
                        <td>{cohortStat(data, c).n}</td>
                        <td>
                          {TEXT_COUNTS[c] === 0
                            ? t('av_no')
                            : TEXT_COUNTS[c] >= MIN_TEXTS
                              ? t('av_ok')
                              : t('av_lo')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            }
          />

          <AiCard title={t('ex_t')} sub={t('ex_s')} right={<Ribbon k="synf0" />}>
            {examples.length ? (
              <ul className={ai.fbk}>
                {examples.map((f) => (
                  <li key={f.id}>
                    <span className={ai.m}>
                      <span className={ai.ty}>{nm.cohort(f.c)}</span>
                      <span className={ai.ty} title={t('th_tag')}>
                        {t('th_tag')}: {t(`th_${f.th}`)}
                      </span>
                      <span className={ai.ty}>{t(`lang_${f.lg}`)}</span>
                    </span>
                    <q lang={f.lg} dir={f.lg === 'ar' ? 'rtl' : 'ltr'}>
                      {f.tx}
                    </q>
                  </li>
                ))}
              </ul>
            ) : (
              <p className={ai.mut}>{t('th_ex0')}</p>
            )}
          </AiCard>
        </>
      )}
    </div>
  );
}
