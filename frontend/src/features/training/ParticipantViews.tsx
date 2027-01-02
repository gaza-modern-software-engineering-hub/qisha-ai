import { useRef, useState } from 'react';
import { Link } from 'react-router';
import { Dumbbell, DumbbellLegend, Skills } from './charts';
import { TIcon } from './icons';
import {
  activityEvents,
  avg,
  cohortOptions,
  enrollmentsFor,
  filterParticipants,
  getProgram,
  lastActivity,
  paginate,
  participantIds,
  skillsFor,
} from './model';
import { paths } from './paths';
import type { ViewProps } from './ProgramsView';
import type { ParticipantFilters, SkillId } from './types';
import {
  Bar,
  Crumbs,
  Hero,
  Ltr,
  Num,
  Pair,
  Pill,
  Skeleton,
  StateBox,
  StatusBadge,
  UnavailableButton,
  useNames,
  useT,
  useTooltip,
} from './ui';
import styles from './Training.module.css';

const NO_FILTERS: ParticipantFilters = { q: '', prog: 'all', coh: 'all' };

/** View 3: participants overview with search, program/cohort filters and real paging over the filtered fixtures. */
export function ParticipantsView({ data, sim, onRetry }: ViewProps) {
  const t = useT();
  const nm = useNames(data);
  const [f, setF] = useState<ParticipantFilters>(NO_FILTERS);
  const [page, setPage] = useState(1);
  const searchRef = useRef<HTMLInputElement>(null);
  const rows = filterParticipants(data, f);
  const pg = paginate(rows, page);
  const cohorts = cohortOptions(data, f.prog);
  const update = (next: Partial<ParticipantFilters>) => {
    setF((cur) => {
      const merged = { ...cur, ...next };
      // The cohort list depends on the program: drop a cohort that no longer belongs to it.
      if (
        merged.coh !== 'all' &&
        merged.prog !== 'all' &&
        data.cohortToProgram[merged.coh as keyof typeof data.cohortToProgram] !== merged.prog
      )
        merged.coh = 'all';
      return merged;
    });
    setPage(1);
  };
  const countText = t('cnt_q', { n: '§' }).split('§');

  let body;
  if (sim === 'loading') body = <Skeleton kind="table" />;
  else if (sim === 'failure') body = <StateBox kind="er" prefix="f_q" action="retry" onAction={onRetry} />;
  else if (sim === 'empty') body = <StateBox kind="nd" prefix="e_q0" />;
  else if (!rows.length)
    body = (
      <StateBox kind="nd" prefix="e_nq" action="reset" onAction={() => (setF(NO_FILTERS), setPage(1))} />
    );
  else
    body = (
      <div className={`${styles.card} ${styles.qTc}`}>
        <div className={styles.tw} tabIndex={0} role="region" aria-label={t('tbl_pl')}>
          <table className={styles.dt}>
            <thead>
              <tr>
                <th scope="col">{t('th_ref')}</th>
                <th scope="col">{t('th_progs')}</th>
                <th scope="col" className={styles.opt}>
                  {t('th_cohs')}
                </th>
                <th scope="col">{t('c_prog')}</th>
                <th scope="col" className={styles.opt}>
                  {t('th_avg')}
                </th>
                <th scope="col" className={styles.opt}>
                  {t('th_last')}
                </th>
                <th scope="col">
                  <span className={styles.sr}>{t('open_prof')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {pg.slice.map((id) => {
                const es = enrollmentsFor(data, id);
                const last = lastActivity(es);
                return (
                  <tr key={id}>
                    <td className={styles.first} data-l={t('th_ref')}>
                      <Link className={styles.nm} to={paths.participant(id)}>
                        <Num>{id}</Num>
                      </Link>
                    </td>
                    <td data-l={t('th_progs')}>
                      {es.map((e) => (
                        <span key={e.prog} className={styles.chip}>
                          {nm.program(getProgram(data, e.prog)!)}
                        </span>
                      ))}
                    </td>
                    <td className={styles.opt} data-l={t('th_cohs')}>
                      {es.map((e) => nm.cohort(e.coh)).join(nm.lang === 'ar' ? '، ' : ', ')}
                    </td>
                    <td data-l={t('c_prog')}>
                      <div className={styles.pc}>
                        <Bar value={avg(es.map((e) => e.progress)) ?? 0} />
                        <b>
                          <Num>{avg(es.map((e) => e.progress))}%</Num>
                        </b>
                      </div>
                    </td>
                    <td className={styles.opt} data-l={t('th_avg')}>
                      <Pair a={avg(es.map((e) => e.pre))} b={avg(es.map((e) => e.post))} />
                    </td>
                    <td className={`${styles.opt} ${styles.dim}`} data-l={t('th_last')}>
                      {last ? <Num>{last}</Num> : '—'}
                    </td>
                    <td className={styles.tdgo}>
                      <Link
                        className={styles.rowgo}
                        to={paths.participant(id)}
                        aria-label={`${t('open_prof')}: ${id}`}
                      >
                        <TIcon name="arrow" />
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className={styles.qPg}>
          <span role="status">
            {t('pg_show', { a: pg.from + 1, b: pg.to, c: pg.total })} · {t('pg_pre')}
          </span>
          <nav className={styles.qPgs} aria-label={t('pg_l')}>
            <button
              type="button"
              className={styles.pv}
              aria-label={t('pg_prev')}
              disabled={pg.page <= 1}
              onClick={() => setPage(pg.page - 1)}
            >
              <TIcon name={nm.lang === 'ar' ? 'chevr' : 'chev'} />
            </button>
            {Array.from({ length: pg.pages }, (_, i) => i + 1).map((n) => (
              <button
                key={n}
                type="button"
                aria-label={t('pg_n', { n })}
                aria-current={n === pg.page ? 'page' : undefined}
                onClick={() => setPage(n)}
              >
                <Num>{n}</Num>
              </button>
            ))}
            <button
              type="button"
              className={styles.nx}
              aria-label={t('pg_next')}
              disabled={pg.page >= pg.pages}
              onClick={() => setPage(pg.page + 1)}
            >
              <TIcon name={nm.lang === 'ar' ? 'chev' : 'chevr'} />
            </button>
          </nav>
        </div>
      </div>
    );

  return (
    <div className={styles.root}>
      <Hero
        kick={t('qk')}
        title={
          <>
            {t('qh1a')} <em>{t('qh1b')}</em>
          </>
        }
        sub={t('qhs')}
        side={
          <>
            <Pill />
            <div className={styles.acts}>
              <UnavailableButton label={t('addp')} />
            </div>
          </>
        }
      />
      <div className={styles.qTb} role="search">
        <label className={styles.qFld}>
          <TIcon name="search" />
          <span className={styles.sr}>{t('sch_ql')}</span>
          <input
            ref={searchRef}
            type="search"
            value={f.q}
            placeholder={t('sch_q')}
            autoComplete="off"
            onChange={(e) => update({ q: e.target.value })}
          />
          {f.q ? (
            <button
              type="button"
              className={styles.clr}
              aria-label={t('clr')}
              onClick={() => {
                update({ q: '' });
                searchRef.current?.focus();
              }}
            >
              <TIcon name="close" />
            </button>
          ) : null}
        </label>
        <label className={styles.qSel}>
          <span className={styles.sr}>{t('fp')}</span>
          <select value={f.prog} onChange={(e) => update({ prog: e.target.value })}>
            <option value="all">{t('allp')}</option>
            {data.programs.map((p) => (
              <option key={p.id} value={p.id}>
                {nm.program(p)}
              </option>
            ))}
          </select>
        </label>
        <label className={styles.qSel}>
          <span className={styles.sr}>{t('fc')}</span>
          <select value={f.coh} onChange={(e) => update({ coh: e.target.value })}>
            <option value="all">{t('allc')}</option>
            {cohorts.map((c) => (
              <option key={c} value={c}>
                {nm.cohort(c)}
              </option>
            ))}
          </select>
        </label>
        <span className={styles.sp} />
        {sim === 'ready' ? (
          <span className={styles.cnt} role="status">
            {countText[0]}
            <b>
              <Num>{rows.length}</Num>
            </b>
            {countText[1]}
          </span>
        ) : null}
      </div>
      <div>{body}</div>
    </div>
  );
}

/** View 4: participant profile (synthetic reference). No risk labels, predictions or Skill Passport implementation. */
export function ParticipantView({
  data,
  sim,
  onRetry,
  participantId,
}: ViewProps & { participantId: string | undefined }) {
  const t = useT();
  const nm = useNames(data);
  const tooltip = useTooltip();
  const known = participantId !== undefined && participantIds(data).includes(participantId);
  const id = known ? participantId : (participantId ?? '—');
  const es = known ? enrollmentsFor(data, id) : [];
  const crumbs = [{ label: t('n_participants'), to: paths.participants() }, { label: <Ltr>{id}</Ltr> }];

  const head = (
    <>
      <Crumbs items={crumbs} />
      <Hero
        kick={t('rk')}
        title={
          <>
            {t('rh1a')}{' '}
            <em>
              <Ltr>{id}</Ltr>
            </em>
          </>
        }
        sub={t('rhs')}
        extra={
          <div className={styles.qChips}>
            <span className={styles.chip}>
              <TIcon name="info" />
              {t('r_ref')}
            </span>
            <span className={styles.chip}>
              <TIcon name="layers" />
              <Num>{es.length}</Num> {t('r_k1')}
            </span>
          </div>
        }
        side={
          <>
            <div className={styles.qPfId}>
              <span className={styles.qPfAv} aria-hidden="true">
                <TIcon name="user" />
              </span>
            </div>
            <div className={styles.acts}>
              <UnavailableButton label={t('expo')} />
            </div>
          </>
        }
      />
    </>
  );

  if (sim === 'loading')
    return (
      <div className={styles.root}>
        {head}
        <Skeleton kind="table" />
      </div>
    );
  if (sim === 'failure')
    return (
      <div className={styles.root}>
        {head}
        <StateBox kind="er" prefix="f_r" action="retry" onAction={onRetry} />
      </div>
    );
  if (sim === 'empty' || !es.length)
    return (
      <div className={styles.root}>
        {head}
        <StateBox kind="nd" prefix="e_r" />
      </div>
    );

  const assessmentCount = es.filter((e) => e.pre !== null).length + es.filter((e) => e.post !== null).length;
  const avgPost = avg(es.map((e) => e.post));
  const kp: [string, string, string | number][] = [
    ['layers', t('r_k1'), es.length],
    ['target', t('r_k2'), `${avg(es.map((e) => e.progress)) ?? 0}%`],
    ['assessments', t('r_k3'), avgPost === null ? '—' : avgPost],
    ['clock', t('r_k4'), assessmentCount],
  ];
  const keys: SkillId[] = [];
  for (const e of es) for (const k of getProgram(data, e.prog)!.sk) if (!keys.includes(k)) keys.push(k);
  const history = activityEvents(data, (e) => e.pid === id);

  return (
    <div className={styles.root} {...tooltip.bind}>
      {head}
      <div className={styles.qKp} role="list">
        {kp.map(([icon, label, value]) => (
          <div key={label} className={`${styles.card} ${styles.qK}`} role="listitem">
            <span className={styles.ki}>
              <TIcon name={icon} />
            </span>
            <div>
              <div className={styles.kl}>{label}</div>
              <div className={styles.kv2}>
                <Num>{value}</Num>
              </div>
              <div className={styles.ks2}>{t('ks')}</div>
            </div>
          </div>
        ))}
      </div>
      <div className={styles.qG}>
        <section className={`${styles.card} ${styles.c5}`} aria-label={t('r_pr')}>
          <div className={styles.ch}>
            <div>
              <h2>{t('r_pr')}</h2>
              <p>{t('r_pr_s')}</p>
            </div>
          </div>
          <div className={styles.qPrl}>
            {es.map((e) => {
              const p = getProgram(data, e.prog)!;
              return (
                <div key={e.prog} className={styles.qPrr}>
                  <div className={styles.top2}>
                    <div>
                      <Link to={paths.program(p.id)}>{nm.program(p)}</Link>
                      <small>
                        {nm.cohort(e.coh)} · <Num>{p.id}</Num>
                      </small>
                    </div>
                    <StatusBadge st={p.st} />
                  </div>
                  <div className={styles.qPr}>
                    <span>{t('prog_il')}</span>
                    <b>
                      <Num>{e.progress}%</Num>
                    </b>
                  </div>
                  <Bar value={e.progress} off={e.progress === 0} />
                </div>
              );
            })}
          </div>
        </section>
        <section className={`${styles.card} ${styles.c7}`} aria-label={t('r_ba')}>
          <div className={styles.ch}>
            <div>
              <h2>{t('r_ba')}</h2>
              <p>{t('r_ba_s')}</p>
            </div>
            <DumbbellLegend />
          </div>
          <Dumbbell
            rows={es.map((e) => {
              const p = getProgram(data, e.prog)!;
              return {
                key: e.prog,
                label: nm.program(p),
                tipLabel: nm.program(p),
                sub: nm.cohort(e.coh),
                to: paths.program(p.id),
                pre: e.pre,
                post: e.post,
              };
            })}
          />
          <div className={`${styles.note} ${styles.bl}`} style={{ marginBlockStart: 12 }}>
            <TIcon name="info" />
            <div>{t('noncausal')}</div>
          </div>
        </section>
        <section className={`${styles.card} ${styles.c5}`} aria-label={t('r_sk')}>
          <div className={styles.ch}>
            <div>
              <h2>{t('r_sk')}</h2>
              <p>{t('r_sk_s')}</p>
            </div>
            <span className={styles.qTag}>{t('ks')}</span>
          </div>
          {assessmentCount ? (
            <Skills list={skillsFor(es, keys)} data={data} />
          ) : (
            <div className={styles.empty}>
              <b>{t('e_as_t')}</b>
              <p>{t('e_as_s')}</p>
            </div>
          )}
        </section>
        <section className={`${styles.card} ${styles.c7}`}>
          <div className={styles.ch}>
            <div>
              <h2>{t('r_hi')}</h2>
              <p>{t('r_hi_s')}</p>
            </div>
          </div>
          {history.length ? (
            <div className={styles.tw} tabIndex={0} role="region" aria-label={t('r_hi')}>
              <table className={styles.dt}>
                <thead>
                  <tr>
                    <th scope="col">{t('th_date')}</th>
                    <th scope="col">{t('th_prog1')}</th>
                    <th scope="col">{t('th_type')}</th>
                    <th scope="col">{t('th_score')}</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((v) => (
                    <tr key={`${v.e.prog}-${v.t}`}>
                      <td className={styles.first} data-l={t('th_date')}>
                        <Num>{v.d}</Num>
                      </td>
                      <td data-l={t('th_prog1')}>
                        {nm.program(getProgram(data, v.e.prog)!)}
                        <span className={styles.sub}>{nm.cohort(v.e.coh)}</span>
                      </td>
                      <td data-l={t('th_type')}>
                        <span className={`${styles.chip}${v.t === 'post' ? '' : ` ${styles.gd}`}`}>
                          {t(v.t)}
                        </span>
                      </td>
                      <td data-l={t('th_score')}>
                        <b>
                          <Num>{v.t === 'post' ? v.e.post : v.e.pre}</Num>
                        </b>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className={styles.empty}>
              <b>{t('e_h_t')}</b>
              <p>{t('e_h_s')}</p>
            </div>
          )}
        </section>
        <section className={styles.c12} aria-label={t('pass')}>
          <div className={styles.qPp}>
            <div className={styles.row}>
              <span className={styles.ico} aria-hidden="true">
                <TIcon name="passport" />
              </span>
              <div>
                <h2>
                  {t('pass')}{' '}
                  <span className={styles.chip}>
                    <TIcon name="lock" />
                    {t('pass_p')}
                  </span>
                </h2>
                <p>{t('pass_t')}</p>
              </div>
            </div>
            <UnavailableButton label={t('pass_b')} plain />
          </div>
        </section>
      </div>
      {tooltip.node}
    </div>
  );
}
