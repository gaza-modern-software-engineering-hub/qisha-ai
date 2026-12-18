import { illustrativeShape } from './fixtures/syntheticInsights';
import { AiFilterBar } from './filters';
import { cohortStat, cohortsInScope, hasEnoughRecords } from './model';
import { gateFor } from './status';
import { useReviews } from './store';
import { StateBox } from './shared';
import { TIcon } from '../../components/icons/TIcon';
import { INSIGHTS } from './fixtures/syntheticInsights';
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
  StatusChip,
  ai,
  an,
  cssVars,
  tipAttr,
  tstyles,
  useAi,
  useAnNames,
} from './ui';
import { componentStatus } from './status';

export function PredictiveView({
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
  const scope = cohortsInScope(data, filters);
  const simGate = gateFor(sim, 'pred');
  const pick = scope.find((c) => c === selection.pc) ?? scope[0];
  const st = pick ? cohortStat(data, pick) : null;
  const enough = pick ? hasEnoughRecords(data, pick) && sim !== 'insufficient' : false;
  const insight = INSIGHTS.find((i) => i.ty === 'pred' && i.c === pick);
  const status = insight ? reviews.review(insight.id, insight.rs) : 'needs';
  const gate = simGate ?? (pick && !enough ? ('g_ins' as const) : null);
  const shape = pick ? illustrativeShape(pick) : [];
  const mx = Math.max(1, ...shape);
  const bins = shape.map((_, i) => `${(i / 10).toFixed(1)}–${((i + 1) / 10).toFixed(1)}`);

  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <AiFilterBar
        data={data}
        filters={filters}
        onChange={onFilter}
        onReset={onReset}
        opts={{ count: scope.length }}
      />
      <Note>{t('pr_h')}</Note>

      {!scope.length ? (
        <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={onReset} />
      ) : (
        <div className={ai.g3x}>
          <div className={ai.col}>
            <AiCard title={t('pr_ov')} sub={t('pr_ov_s')}>
              <div className={ai.pills} role="group" aria-label={t('selc')}>
                {scope.map((c) => {
                  const ok = hasEnoughRecords(data, c);
                  return (
                    <button
                      key={c}
                      type="button"
                      className={`${ai.pill} ${ok ? '' : ai.lo}`}
                      aria-pressed={c === pick}
                      onClick={() => onSelect({ pc: c })}
                    >
                      {ok ? null : <TIcon name="warn" />}
                      {nm.cohort(c)}
                    </button>
                  );
                })}
              </div>
              {pick && st ? (
                <div className={ai.selc}>
                  <div>
                    <b>{nm.cohort(pick)}</b>
                    <small>{nm.program(data.cohorts[pick].programId)}</small>
                  </div>
                  <span className={tstyles.num}>{t('sample_n', { n: st.n })}</span>
                </div>
              ) : null}
            </AiCard>

            {gate ? (
              <Gate k={gate} onBack={simGate ? onBack : undefined} />
            ) : pick ? (
              <AltCard
                title={t('pr_viz')}
                sub={t('pr_viz_s')}
                right={<Ribbon />}
                chart={
                  <div className={an.chart} role="img" aria-label={`${t('pr_viz')}. ${t('illx')}`}>
                    <div className={ai.mv} style={{ blockSize: 190, gap: 6 }}>
                      {shape.map((v, i) => (
                        <i
                          key={i}
                          tabIndex={0}
                          data-tt={tipAttr(bins[i], [[t('pr_share'), `${v}%`]], t('synf'))}
                          style={cssVars({ '--h': `${Math.round((v / mx) * 100)}%` })}
                        />
                      ))}
                    </div>
                    <p className={ai.mut}>{t('pr_x')}</p>
                  </div>
                }
                table={
                  <div className={an.tw2} tabIndex={0} role="region" aria-label={t('pr_viz')}>
                    <table className={an.tbl}>
                      <thead>
                        <tr>
                          <th scope="col">{t('pr_bin')}</th>
                          <th scope="col">{t('pr_share')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {shape.map((v, i) => (
                          <tr key={i}>
                            <th scope="row">
                              <bdi dir="ltr">{bins[i]}</bdi>
                            </th>
                            <td>
                              <bdi dir="ltr">{v}%</bdi>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                }
              />
            ) : null}

            <AiCard title={t('fa_t')} sub={t('fa_s')}>
              <ul className={ai.cp}>
                {(['fa1', 'fa2', 'fa3', 'fa4'] as const).map((k) => (
                  <li key={k}>
                    <TIcon name="nodes" />
                    {t(k)}
                  </li>
                ))}
              </ul>
            </AiCard>
          </div>

          <aside className={`${ai.col} ${ai.side}`}>
            <AiCard title={t('d_ms')} right={<StatusChip kind={componentStatus(sim, 'pred')} />}>
              <DescList
                rows={[
                  [t('d_tg'), <Placeholder key="a">{t('d_tg_v')}</Placeholder>],
                  [t('d_win'), <Placeholder key="b">{t('d_win_v')}</Placeholder>],
                  [t('d_mv'), <Placeholder key="c">{t('d_mv_v')}</Placeholder>],
                  [t('d_pd'), <Placeholder key="d">{t('d_pd_v')}</Placeholder>],
                  [
                    t('d_sc'),
                    pick ? `${nm.program(data.cohorts[pick].programId)} · ${nm.cohort(pick)}` : '—',
                  ],
                ]}
              />
            </AiCard>
            {pick && st ? (
              <AiCard title={t('ds_t')} sub={t('ds_s')}>
                <ul className={ai.fl}>
                  <li>
                    <TIcon name="participants" />
                    <span>{t('ds_en')}</span>
                    <b className={tstyles.num}>{st.n}</b>
                  </li>
                  <li>
                    <TIcon name="assessments" />
                    <span>{t('ds_pre')}</span>
                    <b className={tstyles.num}>{st.pre}</b>
                  </li>
                  <li>
                    <TIcon name="check" />
                    <span>{t('ds_pair')}</span>
                    <b className={tstyles.num}>{st.pair}</b>
                  </li>
                </ul>
                <div className={`${ai.suf} ${enough ? ai.ok : ai.lo}`} role="status">
                  <TIcon name={enough ? 'ok' : 'warn'} />
                  {enough ? t('ds_ok') : t('ds_no')}
                </div>
              </AiCard>
            ) : null}
            {insight && !gate ? (
              <AiCard title={t('d_rs')}>
                <ReviewActions
                  status={status}
                  onChange={(v) => reviews.setReview(insight.id, v)}
                  label={t('d_rs')}
                  idPrefix={`pr-${insight.id}`}
                />
              </AiCard>
            ) : null}
            <AiCard title={t('un_t')}>
              <Bullets keys={['ul1', 'ul2', 'ul3', 'ul4']} />
            </AiCard>
          </aside>
        </div>
      )}
    </div>
  );
}
