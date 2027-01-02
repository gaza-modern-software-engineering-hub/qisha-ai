import { useRef, useState, type CSSProperties } from 'react';
import { Link } from 'react-router';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox, tipAttr, useTooltip } from '../training/ui';
import {
  NO_FILTERS,
  cohortOptions,
  completedRecords,
  fmt,
  signed,
  filterRecords,
  paginate,
  pairingStatus,
  programGroups,
} from './model';
import { paths } from './paths';
import type { RecordFilters, StatusFilter, TypeFilter } from './types';
import {
  AStatus,
  ChangeChip,
  Legend,
  NonCausal,
  Num,
  PrePost,
  Score,
  SectionTabs,
  TypeChip,
  tstyles,
  styles,
  useA,
  useNames,
  usePairs,
  type ViewProps,
} from './ui';

const cssVars = (v: Record<string, string | number>) => v as CSSProperties;
const TYPES: TypeFilter[] = ['all', 'pre', 'post'];
const STATUSES: StatusFilter[] = ['all', 'done', 'wait', 'sched'];

/** Entry links used by the section navigation when no participant is selected yet. */
export const DEFAULT_REF = 'P-1002';
export const DEFAULT_PROGRAM = 'PRG-01';

function ProgramChart({ view, data }: { view: 'chart' | 'table'; data: ViewProps['data'] }) {
  const t = useA();
  const nm = useNames(data);
  const groups = programGroups(data);
  const tooltip = useTooltip();
  const label = (id: string) => nm.programById(id);
  if (view === 'table')
    return (
      <div className={tstyles.tw} tabIndex={0} role="region" aria-label={`${t('a_ch')} · ${t('table_v')}`}>
        <table className={`${tstyles.dt} ${tstyles.qTv}`}>
          <thead>
            <tr>
              <th scope="col">{t('th_prog1')}</th>
              <th scope="col">{t('th_np')}</th>
              <th scope="col">{t('th_pre')}</th>
              <th scope="col">{t('th_post')}</th>
              <th scope="col">{t('th_chg')}</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.program.id}>
                <td className={tstyles.first} data-l={t('th_prog1')}>
                  {nm.program(g.program)}
                </td>
                <td data-l={t('th_np')}>
                  <Num>{g.n}</Num>
                </td>
                <td data-l={t('th_pre')}>
                  <Num>{fmt(g.pre)}</Num>
                </td>
                <td data-l={t('th_post')}>
                  <Num>{fmt(g.post)}</Num>
                </td>
                <td data-l={t('th_chg')}>
                  <ChangeChip d={g.change} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  return (
    <div {...tooltip.bind}>
      <div className={tstyles.qPc2}>
        <div className={tstyles.qAx} aria-hidden="true">
          {[100, 75, 50, 25, 0].map((v) => (
            <span key={v}>{v}</span>
          ))}
        </div>
        <div className={tstyles.qPl}>
          {groups.map((g, i) => (
            <div
              key={g.program.id}
              className={tstyles.qGp}
              tabIndex={0}
              role="img"
              aria-label={`${label(g.program.id)}: ${t('pre')} ${fmt(g.pre)}, ${t('post')} ${fmt(g.post)}`}
              data-tt={tipAttr(
                label(g.program.id),
                [
                  [t('pre_f'), fmt(g.pre)],
                  [t('post_f'), fmt(g.post)],
                  [t('th_np'), g.n],
                ],
                t('a_syn'),
              )}
            >
              <div
                className={tstyles.b}
                style={{ ...cssVars({ '--h': `${g.pre}%` }), animationDelay: `${i * 90}ms` }}
              >
                <em>{fmt(g.pre)}</em>
              </div>
              <div
                className={`${tstyles.b} ${tstyles.po}`}
                style={{ ...cssVars({ '--h': `${g.post}%` }), animationDelay: `${i * 90 + 60}ms` }}
              >
                <em>{fmt(g.post)}</em>
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className={styles.xlab} aria-hidden="true">
        {groups.map((g) => (
          <span key={g.program.id}>{label(g.program.id)}</span>
        ))}
      </div>
      {tooltip.node}
    </div>
  );
}

/** Pagination shared by the records table (prev, numbered pages with aria-current, next). */
function Pager({
  pg,
  onPage,
  lang,
}: {
  pg: ReturnType<typeof paginate>;
  onPage: (n: number) => void;
  lang: 'ar' | 'en';
}) {
  const t = useA();
  return (
    <div className={`${tstyles.qPg} ${styles.t48}`}>
      <span role="status">{t('a_pg', { a: pg.from + 1, b: pg.to, c: pg.total })}</span>
      <nav className={`${tstyles.qPgs} ${styles.pgs}`} aria-label={t('pg_l')}>
        <button
          type="button"
          aria-label={t('pg_prev')}
          disabled={pg.page <= 1}
          onClick={() => onPage(pg.page - 1)}
        >
          <TIcon name={lang === 'ar' ? 'chevr' : 'chev'} />
        </button>
        {Array.from({ length: pg.pages }, (_, i) => i + 1).map((n) => (
          <button
            key={n}
            type="button"
            aria-label={t('pg_n', { n })}
            aria-current={n === pg.page ? 'page' : undefined}
            onClick={() => onPage(n)}
          >
            <Num>{n}</Num>
          </button>
        ))}
        <button
          type="button"
          aria-label={t('pg_next')}
          disabled={pg.page >= pg.pages}
          onClick={() => onPage(pg.page + 1)}
        >
          <TIcon name={lang === 'ar' ? 'chev' : 'chevr'} />
        </button>
      </nav>
    </div>
  );
}

/** View 1: assessments overview. */
export function OverviewView({ data, sim, onRetry }: ViewProps) {
  const t = useA();
  const nm = useNames(data);
  const pairsLabel = usePairs();
  const [f, setF] = useState<RecordFilters>(NO_FILTERS);
  const [page, setPage] = useState(1);
  const [view, setView] = useState<'chart' | 'table'>('chart');
  const searchRef = useRef<HTMLInputElement>(null);

  const rows = filterRecords(data, f);
  const pg = paginate(rows, page);
  const ps = pairingStatus(data);
  const cohorts = cohortOptions(data, f.prog);
  const update = (next: Partial<RecordFilters>) => {
    setF((cur) => {
      const merged = { ...cur, ...next };
      // The cohort list depends on the program: drop a cohort that no longer belongs to it.
      if (merged.coh !== 'all' && merged.prog !== 'all') {
        const c = data.cohorts[merged.coh as keyof typeof data.cohorts];
        if (c && c.programId !== merged.prog) merged.coh = 'all';
      }
      return merged;
    });
    setPage(1);
  };
  const reset = () => {
    setF(NO_FILTERS);
    setPage(1);
  };

  const kp: [string, string, string | number, string][] = [
    ['assessments', t('ak1'), completedRecords(data), t('ak1s', { n: data.records.length })],
    ['layers', t('ak2'), ps.paired, ''],
    ['clock', t('ak3'), ps.awaiting, ''],
    ['pulse', t('ak4'), ps.change === null ? '—' : signed(fmt(ps.change)), t('ak4s')],
  ];

  let body;
  if (sim === 'loading') body = <Skeleton kind="table" />;
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('f_a_t')} body={t('f_a_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty') body = <StateBox kind="nd" title={t('e_a0_t')} body={t('e_a0_s')} />;
  else
    body = (
      <>
        <div className={tstyles.qKp} role="list">
          {kp.map(([icon, label, value, sub]) => (
            <div key={label} className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
              <span className={tstyles.ki}>
                <TIcon name={icon} />
              </span>
              <div>
                <div className={tstyles.kl}>{label}</div>
                <div className={tstyles.kv2}>
                  <Num>{value}</Num>
                </div>
                <div className={tstyles.ks2}>{sub || t('aks')}</div>
              </div>
            </div>
          ))}
        </div>

        <div className={tstyles.qG}>
          <section className={`${tstyles.card} ${tstyles.c7}`} aria-label={t('a_ch')}>
            <div className={tstyles.ch}>
              <div>
                <h2>{t('a_ch')}</h2>
                <p>{t('a_ch_s')}</p>
              </div>
              <div className={`${styles.pick} ${styles.t48}`}>
                <Legend />
                <div className={tstyles.qSeg} role="group" aria-label={t('tv_l')}>
                  <button type="button" aria-pressed={view === 'chart'} onClick={() => setView('chart')}>
                    <TIcon name="chart" />
                    {t('chart_v')}
                  </button>
                  <button type="button" aria-pressed={view === 'table'} onClick={() => setView('table')}>
                    <TIcon name="table" />
                    {t('table_v')}
                  </button>
                </div>
              </div>
            </div>
            <ProgramChart view={view} data={data} />
          </section>

          <section className={`${tstyles.card} ${tstyles.c5}`} aria-label={t('a_ps')}>
            <div className={tstyles.ch}>
              <div>
                <h2>{t('a_ps')}</h2>
                <p>{t('a_ps_s')}</p>
              </div>
              <span className={tstyles.qTag}>
                <Num>{ps.total}</Num> {t('a_enr')}
              </span>
            </div>
            <div
              className={styles.stk}
              role="img"
              aria-label={`${t('a_paired')}: ${ps.paired}, ${t('a_wait')}: ${ps.awaiting}, ${t('a_notst')}: ${ps.notStarted}`}
            >
              <i className={styles.p} style={cssVars({ '--f': ps.paired })} />
              <i className={styles.w} style={cssVars({ '--f': ps.awaiting })} />
              <i className={styles.s} style={cssVars({ '--f': ps.notStarted })} />
            </div>
            <div className={styles.sl}>
              <div className={styles.p}>
                <i />
                {t('a_paired')}
                <b>
                  <Num>{ps.paired}</Num>
                </b>
              </div>
              <div className={styles.w}>
                <i />
                {t('a_wait')}
                <b>
                  <Num>{ps.awaiting}</Num>
                </b>
              </div>
              <div className={styles.s}>
                <i />
                {t('a_notst')}
                <b>
                  <Num>{ps.notStarted}</Num>
                </b>
              </div>
            </div>
            <div className={styles.gap}>
              <span className={styles.mu}>
                {t('pre')} / {t('post')} · {pairsLabel(ps.paired)}
              </span>
              <div
                style={{
                  display: 'flex',
                  gap: 10,
                  alignItems: 'center',
                  marginBlockStart: 6,
                  flexWrap: 'wrap',
                }}
              >
                <b>
                  <PrePost a={ps.pre} b={ps.post} />
                </b>
                <ChangeChip d={ps.change} />
              </div>
              <p className={`${styles.hint} ${styles.gap}`}>{t('a_round')}</p>
            </div>
          </section>
        </div>

        <div className={`${tstyles.qTb} ${styles.t48}`} role="search">
          <label className={tstyles.qFld}>
            <TIcon name="search" />
            <span className={tstyles.sr}>{t('a_schl')}</span>
            <input
              ref={searchRef}
              type="search"
              value={f.q}
              placeholder={t('a_sch')}
              autoComplete="off"
              onChange={(e) => update({ q: e.target.value })}
            />
            {f.q ? (
              <button
                type="button"
                className={tstyles.clr}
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
          <div className={tstyles.qSeg} role="group" aria-label={t('a_typl')}>
            {TYPES.map((x) => (
              <button key={x} type="button" aria-pressed={f.type === x} onClick={() => update({ type: x })}>
                {x === 'all' ? t('all') : t(x === 'pre' ? 'pre' : 'post')}
              </button>
            ))}
          </div>
          <label className={tstyles.qSel}>
            <span className={tstyles.sr}>{t('a_stl')}</span>
            <select value={f.status} onChange={(e) => update({ status: e.target.value as StatusFilter })}>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s === 'all' ? t('a_stall') : t(`a_s_${s}`)}
                </option>
              ))}
            </select>
          </label>
          <label className={tstyles.qSel}>
            <span className={tstyles.sr}>{t('fp')}</span>
            <select value={f.prog} onChange={(e) => update({ prog: e.target.value })}>
              <option value="all">{t('allp')}</option>
              {data.programs.map((p) => (
                <option key={p.id} value={p.id}>
                  {nm.program(p)}
                </option>
              ))}
            </select>
          </label>
          <label className={tstyles.qSel}>
            <span className={tstyles.sr}>{t('fc')}</span>
            <select value={f.coh} onChange={(e) => update({ coh: e.target.value })}>
              <option value="all">{t('allc')}</option>
              {cohorts.map((c) => (
                <option key={c} value={c}>
                  {nm.cohort(c)}
                </option>
              ))}
            </select>
          </label>
        </div>

        {rows.length === 0 ? (
          <StateBox kind="nd" title={t('e_na_t')} body={t('e_na_s')} action="reset" onAction={reset} />
        ) : (
          <div className={`${tstyles.card} ${tstyles.qTc} ${styles.t48}`}>
            <div className={tstyles.tw} tabIndex={0} role="region" aria-label={t('a_tbl')}>
              <table className={tstyles.dt}>
                <thead>
                  <tr>
                    <th scope="col">{t('th_ref')}</th>
                    <th scope="col">{t('th_type')}</th>
                    <th scope="col">{t('th_prog1')}</th>
                    <th scope="col" className={tstyles.opt}>
                      {t('th_c')}
                    </th>
                    <th scope="col">{t('th_score')}</th>
                    <th scope="col">{t('a_th_st')}</th>
                    <th scope="col" className={tstyles.opt}>
                      {t('th_date')}
                    </th>
                    <th scope="col">
                      <span className={tstyles.sr}>{t('a_open')}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {pg.slice.map((r) => (
                    <tr key={r.id}>
                      <td className={tstyles.first} data-l={t('th_ref')}>
                        <Link className={tstyles.nm} to={paths.record(r.id)}>
                          <Num>{r.participantRef}</Num>
                        </Link>
                        <small className={tstyles.dim} style={{ display: 'block' }}>
                          <Num>{r.id}</Num>
                        </small>
                      </td>
                      <td data-l={t('th_type')}>
                        <TypeChip type={r.type} />
                      </td>
                      <td data-l={t('th_prog1')}>{nm.programById(r.programId)}</td>
                      <td className={tstyles.opt} data-l={t('th_c')}>
                        {nm.cohort(r.cohort)}
                      </td>
                      <td data-l={t('th_score')}>
                        <b>
                          <Score v={r.score} />
                        </b>
                      </td>
                      <td data-l={t('a_th_st')}>
                        <AStatus st={r.status} />
                      </td>
                      <td className={`${tstyles.opt} ${tstyles.dim}`} data-l={t('th_date')}>
                        {r.date ? <Num>{r.date}</Num> : t('a_nodate')}
                      </td>
                      <td className={tstyles.tdgo}>
                        <Link
                          className={tstyles.rowgo}
                          to={paths.record(r.id)}
                          aria-label={`${t('a_open')}: ${r.id}`}
                        >
                          <TIcon name="arrow" />
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager pg={pg} onPage={setPage} lang={nm.lang} />
            <p className={`${styles.hint} ${styles.brk}`}>
              {t('a_brk', {
                d: rows.filter((r) => r.status === 'done').length,
                w: rows.filter((r) => r.status === 'wait').length,
                s: rows.filter((r) => r.status === 'sched').length,
              })}
            </p>
          </div>
        )}
        <NonCausal style={{ marginBlockStart: 12 }} />
      </>
    );

  return (
    <div className={tstyles.root}>
      <Hero
        kick={t('a_kick')}
        title={
          <>
            {t('a_h1a')} <em>{t('a_h1b')}</em>
          </>
        }
        sub={t('a_hs')}
        extra={
          <SectionTabs
            current="overview"
            history={paths.history(DEFAULT_REF)}
            compare={paths.compare(DEFAULT_REF, DEFAULT_PROGRAM)}
          />
        }
      />
      {body}
    </div>
  );
}
