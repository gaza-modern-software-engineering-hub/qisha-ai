import { Link } from 'react-router';
import { TIcon } from '../training/icons';
import { Crumbs, Hero, Skeleton, StateBox, tipAttr, useTooltip } from '../training/ui';
import { change, counterpart, getEnrolment, getRecord } from './model';
import { paths } from './paths';
import {
  AStatus,
  ChangeChip,
  NonCausal,
  Num,
  Score,
  SectionTabs,
  TypeChip,
  tstyles,
  styles,
  useA,
  useNames,
  type ViewProps,
} from './ui';

/** View 2: a single assessment record with skill-level scores. */
export function DetailsView({ data, sim, onRetry, recordId }: ViewProps & { recordId: string }) {
  const t = useA();
  const nm = useNames(data);
  const tooltip = useTooltip();
  const rec = getRecord(data, recordId);
  const other = rec ? counterpart(data, rec) : undefined;
  const enrol = rec ? getEnrolment(data, rec.participantRef, rec.programId) : undefined;
  const pre = rec?.type === 'pre' ? rec : other?.type === 'pre' ? other : undefined;
  const post = rec?.type === 'post' ? rec : other?.type === 'post' ? other : undefined;
  const diff = change(pre?.score ?? null, post?.score ?? null);

  const crumbs = [{ label: t('tb_ov'), to: paths.overview() }, { label: <Num>{recordId}</Num> }];

  let body;
  if (sim === 'loading') body = <Skeleton kind="cards" />;
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('f_a_t')} body={t('f_a_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty' || !rec) body = <StateBox kind="nd" title={t('e_a0_t')} body={t('e_a0_s')} />;
  else {
    const value = rec.score;
    body = (
      <div className={tstyles.qG}>
        <section
          className={`${tstyles.card} ${tstyles.c4} ${styles.sc} ${styles[rec.type]}`}
          aria-label={t('d_score')}
        >
          <div className={styles.tp}>
            <TypeChip type={rec.type} />
            <AStatus st={rec.status} />
          </div>
          {value === null ? (
            <>
              <div className={`${styles.big} ${styles.none}`}>—</div>
              <p className={styles.mu}>
                <b>{t('d_nos')}</b>
                <br />
                {t('d_nos_s')}
              </p>
            </>
          ) : (
            <>
              <div className={styles.big}>
                <Num>{value}</Num>
                <small>{t('d_scale')}</small>
              </div>
              <div className={styles.meter} role="img" aria-label={`${value} / 100`}>
                <i style={{ ['--v' as string]: `${value}%` }} />
              </div>
            </>
          )}
          <div className={styles.meta}>
            <span className={tstyles.chip}>{nm.programById(rec.programId)}</span>
            <span className={tstyles.chip}>{nm.cohort(rec.cohort)}</span>
          </div>
        </section>

        <section className={`${tstyles.card} ${tstyles.c8}`} aria-label={t('d_sk')}>
          <div className={tstyles.ch}>
            <div>
              <h2>{t('d_sk')}</h2>
              <p>{t('d_sk_s')}</p>
            </div>
          </div>
          {rec.skills.every((s) => s.score === null) ? (
            <p className={styles.mu}>{t('d_nos_s')}</p>
          ) : (
            <div className={styles.skrows}>
              {rec.skills.map((s, i) => {
                const prev =
                  rec.type === 'post' ? (pre?.skills.find((x) => x.key === s.key)?.score ?? null) : null;
                return (
                  <div
                    key={s.key}
                    className={styles.skrow}
                    tabIndex={0}
                    data-tt={tipAttr(
                      nm.skill(s.key),
                      [
                        [t(rec.type === 'pre' ? 'pre_f' : 'post_f'), s.score ?? '—'],
                        ...(rec.type === 'post'
                          ? ([[t('pre_f'), prev ?? '—']] as [string, string | number][])
                          : []),
                      ],
                      t('a_syn'),
                    )}
                  >
                    <span>{nm.skill(s.key)}</span>
                    <span className={`${styles.skbar} ${s.score === null ? styles.na : ''}`}>
                      {s.score === null ? null : (
                        <i
                          className={rec.type === 'post' ? styles.po : ''}
                          style={{ ['--v' as string]: `${s.score}%`, animationDelay: `${i * 70}ms` }}
                        />
                      )}
                      {prev === null ? null : (
                        <b className={styles.mark} style={{ ['--v' as string]: `${prev}%` }} />
                      )}
                    </span>
                    <strong>
                      <Score v={s.score} />
                    </strong>
                  </div>
                );
              })}
            </div>
          )}
          {rec.type === 'post' ? <p className={`${styles.hint} ${styles.gap}`}>{t('d_sk_pre')}</p> : null}
          <p className={`${styles.hint} ${styles.gap}`}>{t('sk_n')}</p>
        </section>

        <section className={`${tstyles.card} ${tstyles.c5}`} aria-label={t('d_info')}>
          <div className={tstyles.ch}>
            <h2>{t('d_info')}</h2>
          </div>
          <dl className={styles.dl}>
            <div>
              <dt>{t('r_id')}</dt>
              <dd>
                <Num>{rec.id}</Num>
              </dd>
            </div>
            <div>
              <dt>{t('r_part')}</dt>
              <dd>
                <Link to={paths.history(rec.participantRef)}>
                  <Num>{rec.participantRef}</Num>
                </Link>
              </dd>
            </div>
            <div>
              <dt>{t('r_prog')}</dt>
              <dd>{nm.programById(rec.programId)}</dd>
            </div>
            <div>
              <dt>{t('th_c')}</dt>
              <dd>{nm.cohort(rec.cohort)}</dd>
            </div>
            <div>
              <dt>{t('th_type')}</dt>
              <dd>{t(rec.type === 'pre' ? 'pre_f' : 'post_f')}</dd>
            </div>
            <div>
              <dt>{t('r_date')}</dt>
              <dd>{rec.date ? <Num>{rec.date}</Num> : t('a_nodate')}</dd>
            </div>
            <div>
              <dt>{t('r_scale')}</dt>
              <dd>{t('r_scale_v')}</dd>
            </div>
          </dl>
        </section>

        <section className={`${tstyles.card} ${tstyles.c7}`} aria-label={t('d_pair')}>
          <div className={tstyles.ch}>
            <div>
              <h2>{t('d_pair')}</h2>
              <p>{t('d_pair_s')}</p>
            </div>
          </div>
          {!other || other.score === null || rec.score === null ? (
            <>
              <p>
                <b>{t('d_nop')}</b>
              </p>
              <p className={styles.mu}>{t('d_nop_s')}</p>
            </>
          ) : (
            <div className={styles.pairrow}>
              <div>
                <span className={styles.mu}>{t(other.type === 'pre' ? 'pre_f' : 'post_f')}</span>
                <div className={styles.pv}>
                  <Num>{other.score}</Num>
                </div>
              </div>
              <div>
                <span className={styles.mu}>{t('d_this')}</span>
                <div className={styles.pv}>
                  <Num>{rec.score}</Num>
                </div>
              </div>
              <ChangeChip d={diff} large />
            </div>
          )}
          <div className={`${styles.pick} ${styles.t48} ${styles.gap}`}>
            {enrol && enrol.pre !== null ? (
              <Link
                className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
                to={paths.compare(rec.participantRef, rec.programId)}
              >
                <TIcon name="layers" />
                {t('d_cmp')}
              </Link>
            ) : null}
            <Link
              className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
              to={paths.history(rec.participantRef)}
            >
              <TIcon name="clock" />
              {t('d_hist')}
            </Link>
          </div>
          <NonCausal style={{ marginBlockStart: 12 }} />
        </section>
      </div>
    );
  }

  return (
    <div className={tstyles.root} {...tooltip.bind}>
      <Crumbs items={crumbs} />
      <Hero
        kick={t('d_kick')}
        title={<Num>{recordId}</Num>}
        sub={t('d_sub')}
        extra={
          <SectionTabs
            current="overview"
            history={paths.history(rec?.participantRef ?? 'P-1002')}
            compare={paths.compare(rec?.participantRef ?? 'P-1002', rec?.programId ?? 'PRG-01')}
          />
        }
      />
      {body}
      {tooltip.node}
    </div>
  );
}
