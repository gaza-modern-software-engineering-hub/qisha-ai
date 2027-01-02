import { useState } from 'react';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox, tipAttr, useTooltip } from '../training/ui';
import { fmt, heatColor, heatmap, pairs, signed, skillKeysIn, skillStat } from './model';
import { paths } from './paths';
import {
  ChangeChip,
  Legend,
  NonCausal,
  Num,
  SectionTabs,
  tstyles,
  styles,
  useA,
  useNames,
  usePairs,
  type ViewProps,
} from './ui';
import { DEFAULT_PROGRAM, DEFAULT_REF } from './OverviewView';

/** View 5: skill-level results and the cohort × skill heatmap. */
export function SkillsView({ data, sim, onRetry }: ViewProps) {
  const t = useA();
  const nm = useNames(data);
  const pairsLabel = usePairs();
  const tooltip = useTooltip();
  const [prog, setProg] = useState('all');
  const base = pairs(data, (e) => prog === 'all' || e.programId === prog);
  const keys = skillKeysIn(data, base);
  const hm = heatmap(data, base);

  let body;
  if (sim === 'loading') body = <Skeleton kind="cards" />;
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('f_a_t')} body={t('f_a_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty' || !keys.length)
    body = <StateBox kind="nd" title={t('e_a0_t')} body={t('e_a0_s')} />;
  else
    body = (
      <>
        <section aria-label={t('s_by')}>
          <div className={tstyles.ch} style={{ marginBlockStart: 12 }}>
            <div>
              <h2>{t('s_by')}</h2>
              <p>{t('s_by_s')}</p>
            </div>
            <Legend />
          </div>
          <div className={styles.skg}>
            {keys.map((k, i) => {
              const s = skillStat(base, k);
              const d = s.delta;
              return (
                <article
                  key={k}
                  className={`${tstyles.card} ${styles.skc}`}
                  tabIndex={0}
                  data-tt={tipAttr(
                    nm.skill(k),
                    [
                      [t('pre_f'), s.pre === null ? '—' : fmt(s.pre)],
                      [t('post_f'), s.post === null ? '—' : fmt(s.post)],
                      [t('th_np'), s.n],
                    ],
                    t('a_syn'),
                  )}
                >
                  <div className={styles.row}>
                    <h3>{nm.skill(k)}</h3>
                    <ChangeChip d={d} />
                  </div>
                  <div
                    className={styles.dual}
                    role="img"
                    aria-label={`${nm.skill(k)}: ${t('pre')} ${s.pre === null ? '—' : fmt(s.pre)}, ${t('post')} ${s.post === null ? '—' : fmt(s.post)}`}
                  >
                    {(['pre', 'post'] as const).map((w, n) => (
                      <div key={w} className={`${styles.drow} ${w === 'pre' ? styles.dpre : styles.dpost}`}>
                        <span>{t(w === 'pre' ? 'pre_s' : 'post_s')}</span>
                        <span className={styles.dtrack}>
                          {s[w] === null ? null : (
                            <i
                              style={{
                                ['--v' as string]: `${s[w]}%`,
                                animationDelay: `${i * 80 + n * 60}ms`,
                              }}
                            />
                          )}
                        </span>
                        <b>{s[w] === null ? '—' : <Num>{fmt(s[w])}</Num>}</b>
                      </div>
                    ))}
                  </div>
                  <div className={styles.ft}>{pairsLabel(s.n)}</div>
                </article>
              );
            })}
          </div>
          <p className={`${styles.hint} ${styles.gap}`}>{t('sk_n')}</p>
        </section>

        <section className={`${tstyles.card} ${styles.gap} ${styles.mw0}`} aria-label={t('s_hm')}>
          <div className={tstyles.ch}>
            <div>
              <h2>{t('s_hm')}</h2>
              <p>{t('s_hm_s')}</p>
            </div>
          </div>
          <div className={styles.hmw} tabIndex={0} role="region" aria-label={t('s_tbl')}>
            <table className={styles.hm}>
              <thead>
                <tr>
                  <td aria-hidden="true" style={{ background: 'none', boxShadow: 'none' }} />
                  {hm.skills.map((k) => (
                    <th key={k} scope="col">
                      {nm.skill(k)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {hm.cohorts.map((c, r) => (
                  <tr key={c}>
                    <th scope="row">{nm.cohort(c)}</th>
                    {hm.skills.map((k, j) => {
                      const cell = hm.cells[r][j];
                      if (!cell)
                        return (
                          <td
                            key={k}
                            className={styles.na}
                            tabIndex={0}
                            data-tt={tipAttr(
                              `${nm.cohort(c)} · ${nm.skill(k)}`,
                              [[t('s_leg'), t('s_na')]],
                              t('a_syn'),
                            )}
                          >
                            <span aria-hidden="true">—</span>
                            <span className={tstyles.sr}>{t('s_na')}</span>
                          </td>
                        );
                      const rounded = fmt(cell.delta);
                      const cls = rounded > 0 ? '' : rounded < 0 ? styles.neg : styles.zr;
                      return (
                        <td
                          key={k}
                          className={`${cls} ${cell.n === 1 ? styles.one : ''}`}
                          style={
                            rounded > 0 ? { background: heatColor(cell.delta, hm.min, hm.max) } : undefined
                          }
                          tabIndex={0}
                          data-tt={tipAttr(
                            `${nm.cohort(c)} · ${nm.skill(k)}`,
                            [
                              [t('s_leg'), signed(rounded)],
                              [t('th_np'), cell.n],
                            ],
                            t('a_syn'),
                          )}
                        >
                          {rounded > 0 ? <TIcon name="up" /> : rounded < 0 ? <TIcon name="down" /> : null}
                          <Num>{signed(rounded)}</Num>
                          <small>{cell.n === 1 ? pairsLabel(1) : pairsLabel(cell.n)}</small>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className={styles.scale} role="group" aria-label={t('s_leg')}>
            <span>{t('s_leg')}</span>
            <span className={styles.gl}>{t('s_lo')}</span>
            <span className={styles.bar} aria-hidden="true" />
            <span className={styles.gl}>{t('s_hi')}</span>
            <span>
              <i className={`${styles.sw} ${styles.zr}`} />
              {t('s_zero')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.neg}`} />
              {t('s_dec')}
            </span>
            <span>
              <i className={`${styles.sw} ${styles.na}`} />
              {t('s_na')}
            </span>
          </div>
          {hm.cells.flat().some((c) => c?.n === 1) ? (
            <p className={`${styles.hint} ${styles.gap}`}>
              <span aria-hidden="true">◦ </span>
              {t('s_n1')}
            </p>
          ) : null}
        </section>
        <NonCausal style={{ marginBlockStart: 12 }} />
      </>
    );

  return (
    <div className={tstyles.root} {...tooltip.bind}>
      <Hero
        kick={t('s_kick')}
        title={
          <>
            {t('s_h1a')} <em>{t('s_h1b')}</em>
          </>
        }
        sub={t('s_hs')}
        extra={
          <SectionTabs
            current="skills"
            history={paths.history(DEFAULT_REF)}
            compare={paths.compare(DEFAULT_REF, DEFAULT_PROGRAM)}
          />
        }
      />
      <div className={`${tstyles.qTb} ${styles.t48}`}>
        <label className={tstyles.qSel}>
          <span className={tstyles.sr}>{t('s_prog')}</span>
          <select value={prog} onChange={(e) => setProg(e.target.value)}>
            <option value="all">{t('allp')}</option>
            {data.programs.map((p) => (
              <option key={p.id} value={p.id}>
                {nm.program(p)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {body}
      {tooltip.node}
    </div>
  );
}
