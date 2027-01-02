import { useRef, useState } from 'react';
import { Link } from 'react-router';
import { TIcon } from './icons';
import { assessmentsRecorded, avg, filterPrograms, participantIds, programStats } from './model';
import { paths } from './paths';
import type { Enrollment, Program, ProgramMode, SimState, StatusFilter, TrainingDataset } from './types';
import {
  Bar,
  Hero,
  Num,
  Pair,
  Pill,
  Skeleton,
  StateBox,
  StatusBadge,
  UnavailableButton,
  useNames,
  useT,
} from './ui';
import styles from './Training.module.css';

export interface ViewProps {
  data: TrainingDataset;
  /** Simulated condition, owned by the host (development preview). */
  sim: SimState;
  onRetry: () => void;
}

const STATUSES: StatusFilter[] = ['all', 'active', 'up', 'done', 'draft'];

function AvatarStack({ es }: { es: Enrollment[] }) {
  const ids = [...new Set(es.map((e) => e.pid))];
  return (
    <div className={styles.qAv} aria-hidden="true">
      {ids.slice(0, 4).map((i) => (
        <span key={i}>{i.slice(-2)}</span>
      ))}
      {ids.length > 4 ? <span className={styles.more}>+{ids.length - 4}</span> : null}
    </div>
  );
}

export function Dates({ p }: { p: Program }) {
  const t = useT();
  return p.s && p.e ? (
    <>
      <Num>{p.s}</Num> <TIcon name="arrow" className={styles.fw} /> <Num>{p.e}</Num>
    </>
  ) : (
    <>{t('tbd')}</>
  );
}

/** View 1: programs overview (cards / table, search, status filter, simulated states). */
export function ProgramsView({ data, sim, onRetry }: ViewProps) {
  const t = useT();
  const nm = useNames(data);
  const [q, setQ] = useState('');
  const [st, setSt] = useState<StatusFilter>('all');
  const [mode, setMode] = useState<ProgramMode>('cards');
  const searchRef = useRef<HTMLInputElement>(null);
  const list = filterPrograms(data, q, st);
  const kp: [string, string, string | number, number][] = [
    ['programs', t('k1'), data.programs.length, 0],
    ['participants', t('k2'), participantIds(data).length, 1],
    ['target', t('k3'), `${avg(data.enrollments.map((e) => e.progress)) ?? 0}%`, 2],
    ['assessments', t('k4'), assessmentsRecorded(data), 3],
  ];
  const resetFilters = () => {
    setQ('');
    setSt('all');
  };

  let body;
  if (sim === 'loading') body = <Skeleton kind={mode} />;
  else if (sim === 'failure') body = <StateBox kind="er" prefix="f_p" action="retry" onAction={onRetry} />;
  else if (sim === 'empty') body = <StateBox kind="nd" prefix="e_p0" />;
  else if (!list.length) body = <StateBox kind="nd" prefix="e_np" action="reset" onAction={resetFilters} />;
  else
    body = (
      <>
        <p className={styles.qLive} role="status">
          {t('cnt_p', { a: list.length, b: data.programs.length })}
        </p>
        {mode === 'cards' ? (
          <div className={styles.qGrid}>
            {list.map((p, i) => {
              const s = programStats(data, p.id);
              return (
                <article
                  key={p.id}
                  className={`${styles.card} ${styles.qPc} ${styles.enter}`}
                  style={{ ['--n' as string]: i + 1 }}
                >
                  <div className={styles.qArt} style={{ ['--gx' as string]: p.gx }}>
                    <span className={styles.code}>{p.id}</span>
                    <StatusBadge st={p.st} />
                    <TIcon name={p.ic} className={styles.qgl} />
                  </div>
                  <div className={styles.qPb}>
                    <h3>
                      <Link to={paths.program(p.id)}>{nm.program(p)}</Link>
                    </h3>
                    <p>{nm.description(p)}</p>
                    <div className={styles.qMs}>
                      <div>
                        <b>
                          <Num>{s.n}</Num>
                        </b>
                        <span>{t('c_part')}</span>
                      </div>
                      <div>
                        <b>
                          <Num>{s.co.length}</Num>
                        </b>
                        <span>{t('c_coh')}</span>
                      </div>
                      <div>
                        <span>{t('c_avg')}</span>
                        <div className={styles.pp2}>
                          {s.pre === null ? '—' : <Pair a={s.pre} b={s.post} />}
                        </div>
                      </div>
                    </div>
                    <div>
                      <div className={styles.qPr}>
                        <span>{t('prog_il')}</span>
                        <b>
                          <Num>{s.prog}%</Num>
                        </b>
                      </div>
                      <Bar value={s.prog} off={!s.n} />
                    </div>
                    <div className={styles.qPf}>
                      {s.n ? <AvatarStack es={s.es} /> : <span />}
                      <span className={styles.qGo}>
                        {t('view_d')}
                        <TIcon name="arrow" className={styles.fw} />
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        ) : (
          <div className={`${styles.card} ${styles.qTc}`}>
            <div className={`${styles.qTw} ${styles.tw}`} tabIndex={0} role="region" aria-label={t('tbl_gl')}>
              <table className={styles.dt}>
                <thead>
                  <tr>
                    <th scope="col">{t('th_prog')}</th>
                    <th scope="col">{t('th_st')}</th>
                    <th scope="col" className={styles.opt}>
                      {t('th_coh')}
                    </th>
                    <th scope="col">{t('th_part')}</th>
                    <th scope="col">{t('th_pg')}</th>
                    <th scope="col" className={styles.opt}>
                      {t('th_pp')}
                    </th>
                    <th scope="col" className={styles.opt}>
                      {t('th_dt')}
                    </th>
                    <th scope="col">
                      <span className={styles.sr}>{t('open')}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((p) => {
                    const s = programStats(data, p.id);
                    return (
                      <tr key={p.id}>
                        <td className={styles.first} data-l={t('th_prog')}>
                          <Link className={styles.nm} to={paths.program(p.id)}>
                            {nm.program(p)}
                          </Link>
                          <span className={styles.sub}>
                            <Num>{p.id}</Num>
                          </span>
                        </td>
                        <td data-l={t('th_st')}>
                          <StatusBadge st={p.st} />
                        </td>
                        <td className={styles.opt} data-l={t('th_coh')}>
                          <Num>{s.co.length}</Num>
                        </td>
                        <td data-l={t('th_part')}>
                          <Num>{s.n}</Num>
                        </td>
                        <td data-l={t('th_pg')}>
                          <div className={styles.pc}>
                            <Bar value={s.prog} off={!s.n} />
                            <b>
                              <Num>{s.prog}%</Num>
                            </b>
                          </div>
                        </td>
                        <td className={styles.opt} data-l={t('th_pp')}>
                          <Pair a={s.pre} b={s.post} />
                        </td>
                        <td className={`${styles.opt} ${styles.dim}`} data-l={t('th_dt')}>
                          <Dates p={p} />
                        </td>
                        <td className={styles.tdgo}>
                          <Link
                            className={styles.rowgo}
                            to={paths.program(p.id)}
                            aria-label={`${t('view_d')}: ${nm.program(p)}`}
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
          </div>
        )}
      </>
    );

  return (
    <div className={styles.root}>
      <Hero
        kick={t('pk')}
        title={
          <>
            {t('ph1a')} <em>{t('ph1b')}</em>
          </>
        }
        sub={t('phs')}
        side={
          <>
            <Pill />
            <div className={styles.acts}>
              <UnavailableButton label={t('newp')} />
            </div>
          </>
        }
      />
      <div className={styles.qKp} role="list">
        {kp.map(([icon, label, value, i]) => (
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
            <div className={styles.mini} aria-hidden="true">
              {[40, 60, 48, 72, 64, 88].map((x, j) => (
                <i
                  key={j}
                  style={{
                    ['--h' as string]: `${Math.round(x * (0.75 + i * 0.08))}%`,
                    animationDelay: `${j * 60}ms`,
                  }}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className={styles.qTb} role="search">
        <label className={styles.qFld}>
          <TIcon name="search" />
          <span className={styles.sr}>{t('sch_l')}</span>
          <input
            ref={searchRef}
            type="search"
            value={q}
            placeholder={t('sch_p')}
            autoComplete="off"
            onChange={(e) => setQ(e.target.value)}
          />
          {q ? (
            <button
              type="button"
              className={styles.clr}
              aria-label={t('clr')}
              onClick={() => {
                setQ('');
                searchRef.current?.focus();
              }}
            >
              <TIcon name="close" />
            </button>
          ) : null}
        </label>
        <div className={styles.qSc}>
          <div className={styles.qSeg} role="group" aria-label={t('stl')}>
            {STATUSES.map((k) => (
              <button key={k} type="button" aria-pressed={st === k} onClick={() => setSt(k)}>
                {k === 'all' ? t('all') : t(`s_${k}`)}
              </button>
            ))}
          </div>
        </div>
        <span className={styles.sp} />
        <div className={styles.qSeg} role="group" aria-label={t('vl')}>
          <button type="button" aria-pressed={mode === 'cards'} onClick={() => setMode('cards')}>
            <TIcon name="grid" />
            {t('v_cards')}
          </button>
          <button type="button" aria-pressed={mode === 'table'} onClick={() => setMode('table')}>
            <TIcon name="list" />
            {t('v_table')}
          </button>
        </div>
      </div>
      <div>{body}</div>
    </div>
  );
}
