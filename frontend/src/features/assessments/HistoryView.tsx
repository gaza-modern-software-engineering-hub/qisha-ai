import { useNavigate, Link } from 'react-router';
import { Dumbbell, DumbbellLegend } from '../training/charts';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox, tipAttr, useTooltip } from '../training/ui';
import {
  avg,
  change,
  enrolmentsFor,
  fmt,
  signed,
  isPair,
  journeyPoints,
  participantRefs,
  sortedRecords,
  type JourneyPoint,
} from './model';
import { paths } from './paths';
import {
  AStatus,
  ChangeChip,
  Legend,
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
import type { AssessmentDataset } from './types';

const W = 560;
const H = 240;
const PAD = { l: 40, r: 18, t: 16, b: 34 };

/** Score journey: points by date (gold = pre, navy = post). Lines join pre→post of the SAME program only. */
function Journey({ data, points }: { data: AssessmentDataset; points: JourneyPoint[] }) {
  const t = useA();
  const nm = useNames(data);
  const times = points.map((p) => Date.parse(p.date));
  const lo = Math.min(...times);
  const hi = Math.max(...times);
  const x = (d: string) =>
    hi === lo ? (W + PAD.l - PAD.r) / 2 : PAD.l + ((Date.parse(d) - lo) / (hi - lo)) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - v / 100) * (H - PAD.t - PAD.b);
  const programs = [...new Set(points.map((p) => p.programId))];
  return (
    <div className={styles.jr}>
      <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={t('h_j')}>
        {[0, 25, 50, 75, 100].map((v) => (
          <g key={v} aria-hidden="true">
            <line className={styles.gl} x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} />
            <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end">
              {v}
            </text>
          </g>
        ))}
        {programs.map((pid) => {
          const a = points.find((p) => p.programId === pid && p.type === 'pre');
          const b = points.find((p) => p.programId === pid && p.type === 'post');
          return a && b ? (
            <line
              key={pid}
              className={styles.ln}
              x1={x(a.date)}
              y1={y(a.value)}
              x2={x(b.date)}
              y2={y(b.value)}
            />
          ) : null;
        })}
        {points.map((p) => (
          <g
            key={`${p.programId}-${p.type}`}
            className={styles.pt}
            tabIndex={0}
            role="img"
            aria-label={`${nm.programById(p.programId)}, ${t(p.type === 'pre' ? 'pre_f' : 'post_f')}: ${p.value}, ${p.date}`}
            data-tt={tipAttr(
              nm.programById(p.programId),
              [
                [t(p.type === 'pre' ? 'pre_f' : 'post_f'), p.value],
                [t('th_date'), p.date],
              ],
              t('a_syn'),
            )}
          >
            <circle
              cx={x(p.date)}
              cy={y(p.value)}
              r={7}
              className={p.type === 'pre' ? styles.pre : styles.pst}
            />
            {/* larger invisible hit area for touch */}
            <circle className={styles.hit} cx={x(p.date)} cy={y(p.value)} r={26} />
          </g>
        ))}
        <text x={PAD.l} y={H - 8} textAnchor="start" aria-hidden="true">
          {points.find((p) => Date.parse(p.date) === lo)?.date}
        </text>
        {hi === lo ? null : (
          <text x={W - PAD.r} y={H - 8} textAnchor="end" aria-hidden="true">
            {points.find((p) => Date.parse(p.date) === hi)?.date}
          </text>
        )}
      </svg>
    </div>
  );
}

/** View 3: every assessment of one participant. */
export function HistoryView({ data, sim, onRetry, participantId }: ViewProps & { participantId: string }) {
  const t = useA();
  const nm = useNames(data);
  const navigate = useNavigate();
  const tooltip = useTooltip();
  const refs = participantRefs(data);
  const es = enrolmentsFor(data, participantId);
  const recs = sortedRecords(data)
    .filter((r) => r.participantRef === participantId)
    .sort((a, b) => ((a.date ?? '9999') < (b.date ?? '9999') ? -1 : 1));
  const ps = es.filter(isPair);
  const avgChange = avg(ps.map((e) => change(e.pre, e.post)));
  const pts = journeyPoints(es);
  const firstCompare = es.find((e) => e.pre !== null) ?? es[0];

  let body;
  if (sim === 'loading') body = <Skeleton kind="cards" />;
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('f_a_t')} body={t('f_a_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty' || !es.length) body = <StateBox kind="nd" title={t('h_e_t')} body={t('h_e_s')} />;
  else
    body = (
      <>
        <div className={tstyles.qKp} role="list">
          {(
            [
              ['assessments', t('h_k1'), recs.filter((r) => r.status === 'done').length],
              ['programs', t('h_k2'), es.length],
              ['layers', t('h_k3'), ps.length],
              ['pulse', t('h_k4'), avgChange === null ? '—' : signed(fmt(avgChange))],
            ] as [string, string, string | number][]
          ).map(([icon, label, value]) => (
            <div key={label} className={`${tstyles.card} ${tstyles.qK}`} role="listitem">
              <span className={tstyles.ki}>
                <TIcon name={icon} />
              </span>
              <div>
                <div className={tstyles.kl}>{label}</div>
                <div className={tstyles.kv2}>
                  <Num>{value}</Num>
                </div>
                <div className={tstyles.ks2}>{t('aks')}</div>
              </div>
            </div>
          ))}
        </div>

        <div className={tstyles.qG}>
          <section className={`${tstyles.card} ${tstyles.c7}`} aria-label={t('h_j')}>
            <div className={tstyles.ch}>
              <div>
                <h2>{t('h_j')}</h2>
                <p>{t('h_j_s')}</p>
              </div>
              <Legend />
            </div>
            {pts.length ? <Journey data={data} points={pts} /> : <p className={styles.mu}>{t('d_nos_s')}</p>}
          </section>

          <section className={`${tstyles.card} ${tstyles.c5}`} aria-label={t('h_pp')}>
            <div className={tstyles.ch}>
              <div>
                <h2>{t('h_pp')}</h2>
                <p>{t('h_pp_s')}</p>
              </div>
              <DumbbellLegend />
            </div>
            <Dumbbell
              rows={es.map((e) => ({
                key: e.programId,
                label: (
                  <>
                    {nm.programById(e.programId)}
                    <span style={{ display: 'block', marginBlockStart: 4 }}>
                      <ChangeChip d={change(e.pre, e.post)} />
                    </span>
                  </>
                ),
                tipLabel: nm.programById(e.programId),
                sub: nm.cohort(e.cohort),
                to: e.pre !== null ? paths.compare(e.participantRef, e.programId) : undefined,
                pre: e.pre,
                post: e.post,
              }))}
            />
          </section>
        </div>

        <section className={`${tstyles.card} ${styles.gap}`} aria-label={t('h_tl')}>
          <div className={tstyles.ch}>
            <div>
              <h2>{t('h_tl')}</h2>
              <p>{t('h_tl_s')}</p>
            </div>
          </div>
          <ol className={styles.tl}>
            {recs.map((r) => (
              <li key={r.id}>
                <span
                  className={`${styles.dot} ${r.score === null ? styles.ns : r.type === 'post' ? styles.po : ''}`}
                  aria-hidden="true"
                />
                <Link to={paths.record(r.id)}>
                  <span className={styles.dd}>{r.date ? <Num>{r.date}</Num> : t('a_nodate')}</span>
                  <span className={styles.pg}>
                    {nm.programById(r.programId)}
                    <small>{nm.cohort(r.cohort)}</small>
                  </span>
                  <TypeChip type={r.type} />
                  <AStatus st={r.status} />
                  <span className={styles.scv}>
                    <Score v={r.score} />
                  </span>
                </Link>
              </li>
            ))}
          </ol>
        </section>
        <NonCausal style={{ marginBlockStart: 12 }} />
      </>
    );

  return (
    <div className={tstyles.root} {...tooltip.bind}>
      <Hero
        kick={t('h_kick')}
        title={
          <>
            {t('h_h1a')} <em>{t('h_h1b')}</em>
          </>
        }
        sub={t('h_hs')}
        extra={
          <SectionTabs
            current="history"
            history={paths.history(participantId)}
            compare={paths.compare(participantId, firstCompare?.programId ?? 'PRG-01')}
          />
        }
      />
      <div className={`${tstyles.qTb} ${styles.t48}`}>
        <label className={styles.pick}>
          <span className={styles.lbl}>{t('pick_p')}</span>
          <span className={tstyles.qSel}>
            <select
              value={participantId}
              onChange={(e) => void navigate(paths.history(e.target.value))}
              aria-label={t('pick_p')}
            >
              {refs.map((r) => (
                <option key={r} value={r}>
                  {r}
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
