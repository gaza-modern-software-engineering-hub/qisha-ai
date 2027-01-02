import { LocalNote } from './ui';
import { StateBox } from './shared';
import { TIcon } from '../../components/icons/TIcon';
import { FACTORS, INSIGHTS } from './fixtures/syntheticInsights';
import { AiFilterBar } from './filters';
import { cohortStat, cohortsInScope } from './model';
import { gateFor } from './status';
import { useReviews } from './store';
import type { AiViewProps } from './types';
import {
  AiCard,
  AltCard,
  Bullets,
  DescList,
  Gate,
  Note,
  Placeholder,
  ReviewActions,
  Ribbon,
  SimBanner,
  ai,
  an,
  cssVars,
  tstyles,
  useAi,
  useAnNames,
} from './ui';

export function ExplainView({
  data,
  sim,
  filters,
  selection,
  onFilter,
  onSelect,
  onReset,
  onBack,
}: AiViewProps) {
  const t = useAi();
  const nm = useAnNames(data);
  const reviews = useReviews();
  const gate = gateFor(sim, 'explain');
  const scope = cohortsInScope(data, filters);
  const options = INSIGHTS.filter((i) => i.ty === 'pred' && scope.includes(i.c));
  const sel = options.find((i) => i.id === selection.xc) ?? options[0];
  const st = sel ? cohortStat(data, sel.c) : null;
  const factor = FACTORS.find((f) => f.key === selection.xf) ?? null;
  const status = sel ? reviews.review(sel.id, sel.rs) : 'needs';

  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <AiFilterBar
        data={data}
        filters={filters}
        onChange={onFilter}
        onReset={onReset}
        opts={{ count: options.length }}
      />
      <Note icon="eye">{t('xp_h')}</Note>

      {!sel ? (
        <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={onReset} />
      ) : (
        <div className={ai.g3x}>
          <div className={ai.col}>
            <AiCard title={t('xp_sel')}>
              <div className={ai.pills} role="group" aria-label={t('xp_sel')}>
                {options.map((i) => (
                  <button
                    key={i.id}
                    type="button"
                    className={ai.pill}
                    aria-pressed={i.id === sel.id}
                    onClick={() => onSelect({ xc: i.id, xf: '' })}
                  >
                    {nm.cohort(i.c)}
                  </button>
                ))}
              </div>
              {st ? (
                <DescList
                  rows={[
                    [t('d_sc'), `${nm.program(data.cohorts[sel.c].programId)} · ${nm.cohort(sel.c)}`],
                    [
                      t('ds_en'),
                      <span key="a" className={tstyles.num}>
                        {st.n}
                      </span>,
                    ],
                    [
                      t('ds_pair'),
                      <span key="b" className={tstyles.num}>
                        {st.pair}
                      </span>,
                    ],
                  ]}
                />
              ) : null}
            </AiCard>

            {gate ? (
              <Gate k={gate} onBack={onBack} />
            ) : (
              <AltCard
                title={t('xp_f')}
                sub={t('xp_f_s')}
                right={<Ribbon />}
                legend={
                  <div className={ai.fxw}>
                    <div className={ai.ax} aria-hidden="true">
                      <span>{t('xp_dn')}</span>
                      <span>{t('xp_up')}</span>
                    </div>
                  </div>
                }
                chart={
                  <div className={ai.fxw}>
                    {FACTORS.map((f) => (
                      <button
                        key={f.key}
                        type="button"
                        className={`${ai.fx} ${f.dir === 1 ? ai.up : ai.dn}`}
                        aria-pressed={factor?.key === f.key}
                        onClick={() => onSelect({ xf: factor?.key === f.key ? '' : f.key })}
                      >
                        <span className={ai.l}>{t(f.key)}</span>
                        <span className={ai.bar2}>
                          <i style={cssVars({ '--w': '35%' })} />
                        </span>
                        <span className={ai.d}>
                          <TIcon name={f.dir === 1 ? 'up' : 'down'} />
                          {f.dir === 1 ? t('xp_up') : t('xp_dn')}
                        </span>
                      </button>
                    ))}
                  </div>
                }
                table={
                  <div className={an.tw2} tabIndex={0} role="region" aria-label={t('xp_tx')}>
                    <table className={an.tbl}>
                      <thead>
                        <tr>
                          <th scope="col">{t('xp_fac')}</th>
                          <th scope="col">{t('xp_dir')}</th>
                          <th scope="col">{t('xp_val')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {FACTORS.map((f) => (
                          <tr key={f.key}>
                            <th scope="row">{t(f.key)}</th>
                            <td>{f.dir === 1 ? t('xp_up') : t('xp_dn')}</td>
                            <td>{t('xp_none')}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                }
              />
            )}
            {gate ? null : (
              <div className={ai.rd} role="status">
                <b>{factor ? t(factor.key) : t('xp_rd')}</b>
                <p>{factor ? t('xp_rd_t') : t('xp_pk')}</p>
              </div>
            )}
            <AiCard title={t('xp_as')}>
              <div className={ai.as}>
                <div className={ai.can}>
                  <h3>
                    <TIcon name="check" />
                    {t('xp_as_a')}
                  </h3>
                  <ul>
                    {['as1', 'as2', 'as3'].map((k) => (
                      <li key={k}>{t(k)}</li>
                    ))}
                  </ul>
                </div>
                <div className={ai.cant}>
                  <h3>
                    <TIcon name="slash" />
                    {t('xp_as_b')}
                  </h3>
                  <ul>
                    {['as4', 'as5', 'as6'].map((k) => (
                      <li key={k}>{t(k)}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </AiCard>
          </div>

          <aside className={`${ai.col} ${ai.side}`}>
            <AiCard title={t('xp_det')}>
              <DescList
                rows={[
                  [t('xp_av'), <Placeholder key="a">{t('xp_av_v')}</Placeholder>],
                  [t('xp_meth'), <Placeholder key="b">{t('xp_meth_v')}</Placeholder>],
                  [t('xp_uc'), <Placeholder key="c">{t('xp_uc_v')}</Placeholder>],
                ]}
              />
            </AiCard>
            <AiCard title={t('xp_rq')} sub={t('xp_rq_s')}>
              <ul className={ai.ck}>
                {['rq1', 'rq2', 'rq3', 'rq4'].map((k) => (
                  <li key={k}>
                    <label>
                      <input
                        type="checkbox"
                        checked={reviews.checked(`${sel.id}:${k}`)}
                        onChange={(e) => reviews.setChecked(`${sel.id}:${k}`, e.target.checked)}
                      />
                      <span>{t(k)}</span>
                    </label>
                  </li>
                ))}
              </ul>
              <LocalNote />
              <ReviewActions
                status={status}
                onChange={(v) => reviews.setReview(sel.id, v)}
                label={t('d_rs')}
                idPrefix={`xp-${sel.id}`}
              />
            </AiCard>
            <AiCard title={t('xp_dq')}>
              <Bullets keys={['ul1', 'ul2']} />
            </AiCard>
          </aside>
        </div>
      )}
    </div>
  );
}
