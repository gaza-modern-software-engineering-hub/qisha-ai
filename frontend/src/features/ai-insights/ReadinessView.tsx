import { TEXT_COUNTS } from './fixtures/syntheticInsights';
import { cohortKeys, cohortStat, dataReadiness } from './model';
import { componentStatus, TOTAL_COMPONENTS, VERIFIED_COMPONENTS } from './status';
import { TIcon } from '../../components/icons/TIcon';
import type { AiViewProps, ComponentKey, StatusKind } from './types';
import {
  AiCard,
  AltCard,
  Bullets,
  DescList,
  Note,
  Placeholder,
  Proposed,
  SimBanner,
  StatusChip,
  ai,
  an,
  tstyles,
  useAi,
  useAnNames,
} from './ui';

const COMPONENTS: { k: ComponentKey; n: string; d: string }[] = [
  { k: 'pred', n: 'cm_p', d: 'cm_pd' },
  { k: 'nlp', n: 'cm_n', d: 'cm_nd' },
  { k: 'expl', n: 'cm_x', d: 'cm_xd' },
  { k: 'recs', n: 'cm_r', d: 'cm_rd' },
  { k: 'adapt', n: 'cm_a', d: 'cm_ad' },
];

const STATUSES: StatusKind[] = ['notconf', 'awaitdata', 'eval', 'unavail', 'preview'];

export function ReadinessView({ data, sim, onBack }: AiViewProps) {
  const t = useAi();
  const nm = useAnNames(data);
  const dr = dataReadiness(data);
  const keys = cohortKeys(data);
  const sums = keys.map((c) => ({ c, ...cohortStat(data, c), tx: TEXT_COUNTS[c] }));
  const total = sums.reduce((s, x) => s + x.n, 0);
  const pre = sums.reduce((s, x) => s + x.pre, 0);
  const pair = sums.reduce((s, x) => s + x.pair, 0);
  const tx = sums.reduce((s, x) => s + x.tx, 0);

  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <Note icon="shield">{t('rd_h')}</Note>

      <AiCard title={t('rd_lg')} sub={t('rd_lg_s')}>
        <div className={ai.lgd}>
          {STATUSES.map((s) => (
            <div key={s}>
              <StatusChip kind={s} />
              <p>{t(`sd_${s}`)}</p>
            </div>
          ))}
        </div>
      </AiCard>

      <section aria-labelledby="rd-c">
        <div className={an.ct}>
          <div>
            <h2 id="rd-c">{t('rd_c')}</h2>
            <p>{t('rd_c_s')}</p>
          </div>
          <span className={tstyles.num}>
            {VERIFIED_COMPONENTS} / {TOTAL_COMPONENTS}
          </span>
        </div>
        <div className={ai.cg}>
          {COMPONENTS.map((c) => (
            <article key={c.k} className={`${tstyles.card} ${ai.ic} ${ai.cm}`} aria-label={t(c.n)}>
              <h3>{t(c.n)}</h3>
              <p className={ai.sub}>{t(c.d)}</p>
              {c.k === 'adapt' ? <Proposed /> : null}
              <StatusChip kind={componentStatus(sim, c.k)} />
              <DescList
                rows={[
                  [t('rw_val'), t(c.k === 'recs' || c.k === 'adapt' ? 'vl_na' : 'vl_no')],
                  [t('rw_ver'), <Placeholder key="v">{t('rw_vp')}</Placeholder>],
                  [t('rw_ev'), <Placeholder key="e">{t('rw_ep')}</Placeholder>],
                  [t('rw_dep'), t('dp_no')],
                  [t('rw_int'), t('it_no')],
                ]}
              />
            </article>
          ))}
        </div>
      </section>

      <div className={ai.g2e}>
        <AltCard
          title={t('dr_t')}
          sub={t('dr_s')}
          chart={
            <ul className={ai.fl}>
              {(
                [
                  ['dr_pre', pre, 'assessments'],
                  ['dr_pair', pair, 'check'],
                  ['dr_txt', tx, 'chat'],
                ] as const
              ).map(([k, v, ic]) => (
                <li key={k}>
                  <TIcon name={ic} />
                  <span>{t(k)}</span>
                  <b className={tstyles.num}>
                    {v} / {total}
                  </b>
                </li>
              ))}
              <li>
                <TIcon name="layers" />
                <span>{t('k_dr_n')}</span>
                <b className={tstyles.num}>{dr.p}%</b>
              </li>
            </ul>
          }
          table={
            <div className={an.tw2} tabIndex={0} role="region" aria-label={t('dr_t')}>
              <table className={an.tbl}>
                <thead>
                  <tr>
                    <th scope="col">{t('av_c')}</th>
                    <th scope="col">{t('av_en')}</th>
                    <th scope="col">{t('dr_pre')}</th>
                    <th scope="col">{t('dr_pair')}</th>
                    <th scope="col">{t('dr_txt')}</th>
                  </tr>
                </thead>
                <tbody>
                  {sums.map((x) => (
                    <tr key={x.c}>
                      <th scope="row">{nm.cohort(x.c)}</th>
                      <td>{x.n}</td>
                      <td>{x.pre}</td>
                      <td>{x.pair}</td>
                      <td>{x.tx}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          }
        />
        <AiCard title={t('mx_t')} sub={t('mx_s')}>
          <div className={`${an.tw2} ${ai.mxw}`} tabIndex={0} role="region" aria-label={t('mx_t')}>
            <table className={`${an.tbl} ${ai.mx}`}>
              <thead>
                <tr>
                  <th scope="col">{t('av_c')}</th>
                  <th scope="col">{t('dr_pre')}</th>
                  <th scope="col">{t('dr_pair')}</th>
                  <th scope="col">{t('dr_txt')}</th>
                </tr>
              </thead>
              <tbody>
                {sums.map((x) => {
                  const cell = (have: number) => {
                    const miss = Math.max(0, x.n - have);
                    return (
                      <td className={miss > 0 ? ai.mi : undefined}>
                        <TIcon name={miss > 0 ? 'warn' : 'check'} />
                        {miss > 0 ? (
                          <>
                            {miss} {t('mx_miss')}
                          </>
                        ) : (
                          t('mx_have')
                        )}
                      </td>
                    );
                  };
                  return (
                    <tr key={x.c}>
                      <th scope="row">{nm.cohort(x.c)}</th>
                      {cell(x.pre)}
                      {cell(x.pair)}
                      {cell(x.tx)}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </AiCard>
      </div>

      <div className={ai.g3}>
        <AiCard title={t('kl_t')}>
          <Bullets keys={['kl1', 'kl2', 'kl3', 'kl4']} icon="warn" />
        </AiCard>
        <AiCard title={t('dp_t')}>
          <ul className={ai.dp}>
            {['dp1', 'dp2', 'dp3', 'dp4'].map((k) => (
              <li key={k}>
                <span>{t(k)}</span>
                <span className={`${ai.st} ${ai.s_notconf}`}>{t('dp_p')}</span>
              </li>
            ))}
          </ul>
        </AiCard>
        <AiCard title={t('ov2_t')} sub={t('ov2_s')}>
          <Bullets keys={['hv1', 'hv2', 'hv3', 'hv4']} icon="shield" />
        </AiCard>
      </div>
    </div>
  );
}
