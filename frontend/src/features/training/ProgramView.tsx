import { useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { Link } from 'react-router';
import { ActivityList, Dumbbell, DumbbellLegend, PairedChart, Ring, Skills } from './charts';
import { TIcon } from './icons';
import {
  activityEvents,
  cohortGroups,
  enrollmentsOf,
  getProgram,
  lastActivity,
  programStats,
  progressBands,
  skillsFor,
} from './model';
import { paths } from './paths';
import { Dates } from './ProgramsView';
import type { ViewProps } from './ProgramsView';
import type { Program, ProgramStats, ProgramTab, TrainingDataset } from './types';
import {
  Bar,
  Crumbs,
  Hero,
  Ltr,
  Num,
  Pair,
  Skeleton,
  StateBox,
  StatusBadge,
  UnavailableButton,
  tipAttr,
  useNames,
  useT,
  useTooltip,
} from './ui';
import styles from './Training.module.css';

function ChartCard({
  data,
  s,
  full,
  tv,
  onTv,
}: {
  data: TrainingDataset;
  s: ProgramStats;
  full: boolean;
  tv: boolean;
  onTv: (v: boolean) => void;
}) {
  const t = useT();
  const has = s.withPre || s.withPost;
  return (
    <section className={`${styles.card} ${full ? styles.c12 : styles.c8}`}>
      <div className={styles.ch}>
        <div>
          <h2>{t('d_pair')}</h2>
          <p>{t('d_pair_s')}</p>
        </div>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
          <span className={styles.qLeg2}>
            <span>
              <i />
              {t('pre_f')}
            </span>
            <span className={styles.po}>
              <i />
              {t('post_f')}
            </span>
          </span>
          <div className={styles.qSeg} role="group" aria-label={t('tv_l')}>
            <button type="button" aria-pressed={!tv} onClick={() => onTv(false)}>
              <TIcon name="chart" />
              {t('chart_v')}
            </button>
            <button type="button" aria-pressed={tv} onClick={() => onTv(true)}>
              <TIcon name="table" />
              {t('table_v')}
            </button>
          </div>
        </div>
      </div>
      {has ? (
        <PairedChart data={data} groups={cohortGroups(s)} asTable={tv} />
      ) : (
        <div className={styles.empty}>
          <span className={`${styles.eic}`}>
            <TIcon name="empty" />
          </span>
          <b>{t('e_as_t')}</b>
          <p>{t('e_as_s')}</p>
        </div>
      )}
      <div className={`${styles.note} ${styles.bl}`} style={{ marginBlockStart: 12 }}>
        <TIcon name="info" />
        <div>{t('noncausal')}</div>
      </div>
    </section>
  );
}

function SkillsCard({ data, p, s }: { data: TrainingDataset; p: Program; s: ProgramStats }) {
  const t = useT();
  return (
    <section className={`${styles.card} ${styles.c5}`} aria-label={t('d_sk')}>
      <div className={styles.ch}>
        <div>
          <h2>{t('d_sk')}</h2>
          <p>{t('d_sk_s')}</p>
        </div>
        <span className={styles.qTag}>{t('ks')}</span>
      </div>
      {s.withPre ? (
        <Skills list={skillsFor(s.es, p.sk)} data={data} />
      ) : (
        <div className={styles.empty}>
          <b>{t('e_as_t')}</b>
          <p>{t('e_as_s')}</p>
        </div>
      )}
    </section>
  );
}

function ParticipantsTable({ data, p }: { data: TrainingDataset; p: Program }) {
  const t = useT();
  const nm = useNames(data);
  const rows = enrollmentsOf(data, p.id);
  return (
    <div className={styles.tw} tabIndex={0} role="region" aria-label={t('d_pp')}>
      <table className={styles.dt}>
        <thead>
          <tr>
            <th scope="col">{t('th_ref')}</th>
            <th scope="col">{t('th_c')}</th>
            <th scope="col">{t('c_prog')}</th>
            <th scope="col">{t('th_pre')}</th>
            <th scope="col">{t('th_post')}</th>
            <th scope="col" className={styles.opt}>
              {t('th_diff')}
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
          {rows.map((e) => {
            const last = lastActivity([e]);
            return (
              <tr key={`${e.pid}-${e.prog}`}>
                <td className={styles.first} data-l={t('th_ref')}>
                  <Link className={styles.nm} to={paths.participant(e.pid)}>
                    <Num>{e.pid}</Num>
                  </Link>
                </td>
                <td data-l={t('th_c')}>{nm.cohort(e.coh)}</td>
                <td data-l={t('c_prog')}>
                  <div className={styles.pc}>
                    <Bar value={e.progress} />
                    <b>
                      <Num>{e.progress}%</Num>
                    </b>
                  </div>
                </td>
                <td data-l={t('th_pre')}>{e.pre === null ? '—' : <Num>{e.pre}</Num>}</td>
                <td data-l={t('th_post')}>{e.post === null ? '—' : <Num>{e.post}</Num>}</td>
                <td className={styles.opt} data-l={t('th_diff')}>
                  {e.pre !== null && e.post !== null ? (
                    <Num>
                      {e.post - e.pre > 0 ? '+' : ''}
                      {e.post - e.pre}
                    </Num>
                  ) : (
                    '—'
                  )}
                </td>
                <td className={`${styles.opt} ${styles.dim}`} data-l={t('th_last')}>
                  {last ? <Num>{last}</Num> : '—'}
                </td>
                <td className={styles.tdgo}>
                  <Link
                    className={styles.rowgo}
                    to={paths.participant(e.pid)}
                    aria-label={`${t('open_prof')}: ${e.pid}`}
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
  );
}

const TABS: { id: ProgramTab; label: string; icon: string }[] = [
  { id: 'ov', label: 'tb_ov', icon: 'overview' },
  { id: 'as', label: 'tb_as', icon: 'assessments' },
  { id: 'pa', label: 'tb_pa', icon: 'participants' },
  { id: 'ac', label: 'tb_ac', icon: 'pulse' },
];

/** View 2: program details with Overview / Assessments / Participants / Activity tabs. */
export function ProgramView({
  data,
  sim,
  onRetry,
  programId,
}: ViewProps & { programId: string | undefined }) {
  const t = useT();
  const nm = useNames(data);
  const tooltip = useTooltip();
  const [tab, setTab] = useState<ProgramTab>('ov');
  const [tv, setTv] = useState(false);
  const tabRefs = useRef<Partial<Record<ProgramTab, HTMLButtonElement | null>>>({});
  const p = getProgram(data, programId);

  if (!p) {
    return (
      <div className={styles.root}>
        <Crumbs items={[{ label: t('n_programs'), to: paths.programs() }, { label: programId ?? '—' }]} />
        <Hero kick={programId ?? '—'} title={t('e_np_t')} sub={t('e_np_s')} />
        <div style={{ marginBlockStart: 12 }}>
          <StateBox kind="nd" prefix="e_np" />
        </div>
      </div>
    );
  }
  const s = programStats(data, p.id);
  const bands = progressBands(s.es);
  const events = activityEvents(data, (e) => e.prog === p.id);

  const focusTab = (next: ProgramTab) => {
    setTab(next);
    requestAnimationFrame(() => tabRefs.current[next]?.focus());
  };
  const onTabKey = (e: KeyboardEvent, i: number) => {
    const dir = nm.lang === 'ar' ? -1 : 1;
    const n = TABS.length;
    let j = -1;
    if (e.key === 'ArrowRight') j = (i + dir + n) % n;
    else if (e.key === 'ArrowLeft') j = (i - dir + n) % n;
    else if (e.key === 'Home') j = 0;
    else if (e.key === 'End') j = n - 1;
    if (j >= 0) {
      e.preventDefault();
      focusTab(TABS[j].id);
    }
  };

  const overview = (
    <div className={styles.qG}>
      <section className={`${styles.card} ${styles.c4}`} aria-label={t('d_prog')}>
        <div className={styles.ch}>
          <div>
            <h2>{t('d_prog')}</h2>
            <p>{t('d_prog_s')}</p>
          </div>
          <span className={styles.qTag}>{t('ks')}</span>
        </div>
        <div className={styles.qRing}>
          <Ring value={s.prog} />
          <div className={styles.qLeg}>
            <div>
              <span>
                <i />
                {t('lg_fin')}
              </span>
              <b>
                <Num>{bands.fin}</Num>
              </b>
            </div>
            <div className={styles.l2}>
              <span>
                <i />
                {t('lg_run')}
              </span>
              <b>
                <Num>{bands.run}</Num>
              </b>
            </div>
            <div className={styles.l3}>
              <span>
                <i />
                {t('lg_no')}
              </span>
              <b>
                <Num>{bands.no}</Num>
              </b>
            </div>
          </div>
        </div>
      </section>
      <section className={`${styles.card} ${styles.c8}`} aria-label={t('d_coh')}>
        <div className={styles.ch}>
          <div>
            <h2>{t('d_coh')}</h2>
            <p>{t('d_coh_s')}</p>
          </div>
        </div>
        {!s.co.length ? (
          <div className={styles.empty}>
            <span className={`${styles.eic}`}>
              <TIcon name="empty" />
            </span>
            <b>{t('e_pp_t')}</b>
            <p>{t('e_pp_s')}</p>
          </div>
        ) : (
          <div className={styles.qCo}>
            {cohortGroups(s).map((g) => (
              <div
                key={g.c}
                className={styles.qCr}
                tabIndex={0}
                data-tt={tipAttr(
                  nm.cohort(g.c),
                  [
                    [t('c_part'), g.n],
                    [t('c_prog'), `${g.progress}%`],
                    [t('pre_f'), g.pre ?? '—'],
                    [t('post_f'), g.post ?? t('na_post')],
                  ],
                  t('tip_f'),
                )}
              >
                <div className={styles.n}>
                  {nm.cohort(g.c)}
                  <span>
                    <Num>{g.n}</Num> {t('c_part')}
                  </span>
                </div>
                <Bar value={g.progress ?? 0} />
                <div className={styles.sc}>
                  <Num>{g.progress}%</Num> <span style={{ color: 'var(--m)' }}>·</span>{' '}
                  <Pair a={g.pre} b={g.post} />
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
      <section className={`${styles.card} ${styles.c4}`} aria-label={t('d_sum')}>
        <div className={styles.ch}>
          <div>
            <h2>{t('d_sum')}</h2>
            <p>{t('d_sum_s')}</p>
          </div>
        </div>
        <div className={styles.qSum}>
          {(
            [
              ['s_enr', s.n],
              ['s_pre', s.withPre],
              ['s_post', s.withPost],
              ['c_coh', s.co.length],
            ] as const
          ).map(([k, v]) => (
            <div key={k}>
              <b>
                <Num>{v}</Num>
              </b>
              <span>{t(k)}</span>
            </div>
          ))}
        </div>
        <div className={styles.qDist} role="group" aria-label={t('s_dist')}>
          {(
            [
              ['lg_fin', bands.fin],
              ['lg_run', bands.run],
              ['lg_no', bands.no],
            ] as const
          ).map(([k, v]) => (
            <div key={k} className={styles.qDr}>
              <span>{t(k)}</span>
              <Bar value={s.n ? Math.round((v / s.n) * 100) : 0} off={!s.n} />
              <b>
                <Num>{v}</Num>
              </b>
            </div>
          ))}
        </div>
      </section>
      <ChartCard data={data} s={s} full={false} tv={tv} onTv={setTv} />
      <SkillsCard data={data} p={p} s={s} />
      <section className={`${styles.card} ${styles.c7}`} aria-label={t('d_act')}>
        <div className={styles.ch}>
          <div>
            <h2>{t('d_act')}</h2>
            <p>{t('d_act_s')}</p>
          </div>
          <button
            type="button"
            className={`${styles.bt} ${styles.tx} ${styles.sm}`}
            onClick={() => focusTab('ac')}
          >
            {t('all_act')}
            <TIcon name="arrow" className={styles.fw} />
          </button>
        </div>
        <ActivityList events={events} max={4} data={data} />
      </section>
    </div>
  );

  const assessments = (
    <div className={styles.qG}>
      <ChartCard data={data} s={s} full tv={tv} onTv={setTv} />
      <section className={`${styles.card} ${styles.c7}`} aria-label={t('d_as')}>
        <div className={styles.ch}>
          <div>
            <h2>{t('d_as')}</h2>
            <p>{t('d_as_s')}</p>
          </div>
          <DumbbellLegend />
        </div>
        {s.n ? (
          <Dumbbell
            rows={s.es.map((e) => ({
              key: `${e.pid}-${e.prog}`,
              label: <Ltr>{e.pid}</Ltr>,
              tipLabel: e.pid,
              sub: nm.cohort(e.coh),
              to: paths.participant(e.pid),
              pre: e.pre,
              post: e.post,
            }))}
          />
        ) : (
          <div className={styles.empty}>
            <b>{t('e_as_t')}</b>
            <p>{t('e_as_s')}</p>
          </div>
        )}
      </section>
      <SkillsCard data={data} p={p} s={s} />
    </div>
  );

  const participants = (
    <section className={styles.card}>
      <div className={styles.ch}>
        <div>
          <h2>{t('d_pp')}</h2>
          <p>{t('d_pp_s')}</p>
        </div>
        <UnavailableButton label={t('addp')} tone="gh" />
      </div>
      {s.n ? (
        <ParticipantsTable data={data} p={p} />
      ) : (
        <div className={styles.empty}>
          <span className={`${styles.eic}`}>
            <TIcon name="participants" />
          </span>
          <b>{t('e_pp_t')}</b>
          <p>{t('e_pp_s')}</p>
        </div>
      )}
    </section>
  );

  const activity = (
    <section className={styles.card} aria-label={t('d_act')}>
      <div className={styles.ch}>
        <div>
          <h2>{t('d_act')}</h2>
          <p>{t('d_act_s')}</p>
        </div>
      </div>
      <ActivityList events={events} max={14} data={data} />
    </section>
  );

  let content;
  if (sim === 'loading') content = <Skeleton kind="table" />;
  else if (sim === 'failure') content = <StateBox kind="er" prefix="f_p" action="retry" onAction={onRetry} />;
  else
    content = (
      <>
        <div className={styles.qTabs} role="tablist" aria-label={t('tabs_l')}>
          {TABS.map((x, i) => (
            <button
              key={x.id}
              ref={(el) => {
                tabRefs.current[x.id] = el;
              }}
              type="button"
              role="tab"
              id={`training-tab-${x.id}`}
              aria-selected={tab === x.id}
              aria-controls="training-pnl"
              tabIndex={tab === x.id ? 0 : -1}
              onClick={() => setTab(x.id)}
              onKeyDown={(e) => onTabKey(e, i)}
            >
              <TIcon name={x.icon} />
              {t(x.label)}
              {x.id === 'pa' ? <span className={styles.ct}>{s.n}</span> : null}
            </button>
          ))}
        </div>
        <div
          className={styles.qPnl}
          id="training-pnl"
          role="tabpanel"
          tabIndex={0}
          aria-labelledby={`training-tab-${tab}`}
        >
          {{ ov: overview, as: assessments, pa: participants, ac: activity }[tab]}
        </div>
      </>
    );

  return (
    <div className={styles.root} {...tooltip.bind}>
      <Crumbs items={[{ label: t('n_programs'), to: paths.programs() }, { label: nm.program(p) }]} />
      <Hero
        kick={p.id}
        title={nm.program(p)}
        sub={nm.description(p)}
        extra={
          <div className={styles.qChips}>
            <StatusBadge st={p.st} />
            <span className={styles.chip}>
              <TIcon name="cal" />
              <Dates p={p} />
            </span>
            <span className={styles.chip}>
              <TIcon name="layers" />
              <Num>{s.co.length}</Num> {t('c_coh')}
            </span>
            <span className={styles.chip}>
              <TIcon name="participants" />
              <Num>{s.n}</Num> {t('c_part')}
            </span>
          </div>
        }
        side={
          <div className={styles.acts}>
            <UnavailableButton label={t('editp')} />
            <UnavailableButton label={t('expo')} />
          </div>
        }
      />
      <div style={{ marginBlockStart: 12 }}>{content}</div>
      {tooltip.node}
    </div>
  );
}
