import { useNavigate } from 'react-router';
import { Dumbbell, DumbbellLegend } from '../training/charts';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox, useTooltip } from '../training/ui';
import { avg, change, comparisonOptions, dayDiff, getEnrolment, pairs } from './model';
import { paths } from './paths';
import {
  ChangeChip,
  NonCausal,
  Num,
  PrePost,
  Score,
  SectionTabs,
  tstyles,
  styles,
  useA,
  useNames,
  usePairs,
  type ViewProps,
} from './ui';

/** View 4: one participant in one program, pre vs post. */
export function CompareView({
  data,
  sim,
  onRetry,
  participantId,
  programId,
}: ViewProps & { participantId: string; programId: string }) {
  const t = useA();
  const nm = useNames(data);
  const pairsLabel = usePairs();
  const navigate = useNavigate();
  const tooltip = useTooltip();
  const options = comparisonOptions(data);
  const e = getEnrolment(data, participantId, programId);
  const diff = e ? change(e.pre, e.post) : null;
  const days = e?.preDate && e.postDate ? dayDiff(e.preDate, e.postDate) : null;
  const cohortPairs = e ? pairs(data, (x) => x.cohort === e.cohort && x.programId === e.programId) : [];
  const cPre = avg(cohortPairs.map((x) => x.pre));
  const cPost = avg(cohortPairs.map((x) => x.post));
  const cDelta = avg(cohortPairs.map((x) => change(x.pre, x.post)));

  let body;
  if (sim === 'loading') body = <Skeleton kind="cards" />;
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('f_a_t')} body={t('f_a_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty' || !e) body = <StateBox kind="nd" title={t('e_a0_t')} body={t('e_a0_s')} />;
  else {
    const hasBoth = e.pre !== null && e.post !== null;
    const skillRows = e.skills.filter((s) => s.pre !== null || s.post !== null);
    body = (
      <>
        <div className={`${styles.cmp} ${hasBoth ? '' : styles.two}`}>
          <section className={`${tstyles.card} ${styles.sc} ${styles.pre}`} aria-label={t('c_pre')}>
            <div className={styles.tp}>
              <span>{t('c_pre')}</span>
              <span className={tstyles.dim}>{e.preDate ? <Num>{e.preDate}</Num> : t('a_nodate')}</span>
            </div>
            <div className={`${styles.big} ${e.pre === null ? styles.none : ''}`}>
              <Score v={e.pre} />
              {e.pre === null ? null : <small>{t('d_scale')}</small>}
            </div>
            {e.pre === null ? null : (
              <div className={styles.meter} role="img" aria-label={`${e.pre} / 100`}>
                <i style={{ ['--v' as string]: `${e.pre}%` }} />
              </div>
            )}
          </section>

          {hasBoth ? (
            <div className={styles.mid}>
              <span className={styles.ln} aria-hidden="true" />
              <span className={styles.mu}>{t('c_diff')}</span>
              <ChangeChip d={diff} large />
              {days === null ? null : <small>{t('c_days', { n: days, count: days })}</small>}
              <span className={styles.ln} aria-hidden="true" />
            </div>
          ) : null}

          <section className={`${tstyles.card} ${styles.sc} ${styles.post}`} aria-label={t('c_post')}>
            <div className={styles.tp}>
              <span>{t('c_post')}</span>
              <span className={tstyles.dim}>{e.postDate ? <Num>{e.postDate}</Num> : t('a_nodate')}</span>
            </div>
            {e.post === null ? (
              <>
                <div className={`${styles.big} ${styles.none}`}>—</div>
                <p className={styles.mu}>
                  <b>{t('c_w_t')}</b>
                  <br />
                  {t('c_w_s')}
                </p>
              </>
            ) : (
              <>
                <div className={styles.big}>
                  <Num>{e.post}</Num>
                  <small>{t('d_scale')}</small>
                </div>
                <div className={styles.meter} role="img" aria-label={`${e.post} / 100`}>
                  <i style={{ ['--v' as string]: `${e.post}%` }} />
                </div>
              </>
            )}
          </section>
        </div>

        {hasBoth ? (
          <div className={tstyles.qG}>
            <section className={`${tstyles.card} ${tstyles.c7}`} aria-label={t('c_sk')}>
              <div className={tstyles.ch}>
                <div>
                  <h2>{t('c_sk')}</h2>
                  <p>{t('c_sk_s')}</p>
                </div>
                <DumbbellLegend />
              </div>
              <Dumbbell
                rows={skillRows.map((s) => ({
                  key: s.k,
                  label: (
                    <>
                      {nm.skill(s.k)}
                      <span style={{ display: 'block', marginBlockStart: 4 }}>
                        <ChangeChip d={change(s.pre, s.post)} />
                      </span>
                    </>
                  ),
                  tipLabel: nm.skill(s.k),
                  pre: s.pre,
                  post: s.post,
                }))}
              />
              <div
                className={`${tstyles.tw} ${styles.gap}`}
                tabIndex={0}
                role="region"
                aria-label={`${t('c_sk')} · ${t('table_v')}`}
              >
                <table className={tstyles.dt}>
                  <thead>
                    <tr>
                      <th scope="col">{t('th_skill')}</th>
                      <th scope="col">{t('th_pre')}</th>
                      <th scope="col">{t('th_post')}</th>
                      <th scope="col">{t('th_chg')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {skillRows.map((s) => (
                      <tr key={s.k}>
                        <td className={tstyles.first} data-l={t('th_skill')}>
                          {nm.skill(s.k)}
                        </td>
                        <td data-l={t('th_pre')}>
                          <Score v={s.pre} />
                        </td>
                        <td data-l={t('th_post')}>
                          <Score v={s.post} />
                        </td>
                        <td data-l={t('th_chg')}>
                          {change(s.pre, s.post) === null ? '—' : <ChangeChip d={change(s.pre, s.post)} />}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className={`${styles.hint} ${styles.gap}`}>{t('sk_n')}</p>
            </section>

            <section className={`${tstyles.card} ${tstyles.c5}`} aria-label={t('c_ctx')}>
              <div className={tstyles.ch}>
                <div>
                  <h2>{t('c_ctx')}</h2>
                  <p>{t('c_ctx_s')}</p>
                </div>
                <span className={tstyles.qTag}>
                  {nm.cohort(e.cohort)} · {pairsLabel(cohortPairs.length)}
                </span>
              </div>
              <div className={styles.ctx}>
                <div className={styles.r}>
                  <div className={styles.t}>
                    <span>{t('c_this')}</span>
                    <b>
                      <PrePost a={e.pre} b={e.post} />
                    </b>
                  </div>
                  <ChangeChip d={diff} />
                </div>
                <div className={styles.r}>
                  <div className={styles.t}>
                    <span>{t('c_coh')}</span>
                    <b>
                      <PrePost a={cPre} b={cPost} />
                    </b>
                  </div>
                  <ChangeChip d={cDelta} />
                  {cohortPairs.length === 1 ? <p className={styles.hint}>{t('c_one')}</p> : null}
                </div>
              </div>
            </section>
          </div>
        ) : null}

        <section className={`${tstyles.card} ${styles.gap}`} aria-label={t('c_shows')}>
          <div className={styles.sn}>
            <div>
              <h2>
                <TIcon name="ok" />
                {t('c_shows')}
              </h2>
              <ul>
                <li>{t('c_s1')}</li>
                <li>{t('c_s2')}</li>
                <li>{t('c_s3')}</li>
              </ul>
            </div>
            <div className={styles.no}>
              <h2>
                <TIcon name="no" />
                {t('c_not')}
              </h2>
              <ul>
                <li>{t('c_n1')}</li>
                <li>{t('c_n2')}</li>
                <li>{t('c_n3')}</li>
              </ul>
            </div>
          </div>
        </section>
        <NonCausal style={{ marginBlockStart: 12 }} />
      </>
    );
  }

  return (
    <div className={tstyles.root} {...tooltip.bind}>
      <Hero
        kick={t('c_kick')}
        title={
          <>
            {t('c_h1a')} <em>{t('c_h1b')}</em>
          </>
        }
        sub={t('c_hs')}
        extra={
          <SectionTabs
            current="compare"
            history={paths.history(participantId)}
            compare={paths.compare(participantId, programId)}
          />
        }
      />
      <div className={`${tstyles.qTb} ${styles.t48}`}>
        <label className={styles.pick}>
          <span className={styles.lbl}>{t('pick_c')}</span>
          <span className={tstyles.qSel}>
            <select
              value={`${participantId}|${programId}`}
              aria-label={t('pick_c')}
              onChange={(ev) => {
                const [p, g] = ev.target.value.split('|');
                void navigate(paths.compare(p, g));
              }}
            >
              {options.map((o) => (
                <option
                  key={`${o.participantRef}|${o.programId}`}
                  value={`${o.participantRef}|${o.programId}`}
                >
                  {o.participantRef} · {nm.programById(o.programId)}
                  {o.post === null ? ` (${t('a_s_wait')})` : ''}
                </option>
              ))}
            </select>
          </span>
        </label>
      </div>
      {body}
      {tooltip.node}
    </div>
  );
}
