import { useId } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { Link } from 'react-router';
import { TIcon } from './icons';
import { Ltr, Num, tipAttr, useNames, useT } from './ui';
import type { ActivityEvent, SkillScore, TrainingDataset } from './types';
import type { CohortGroup } from './model';
import { paths } from './paths';
import styles from './Training.module.css';

const cssVars = (v: Record<string, string | number>) => v as CSSProperties;

/** Progress ring (illustrative value 0–100). */
export function Ring({ value }: { value: number }) {
  const t = useT();
  const gradId = useId();
  const C = 2 * Math.PI * 52;
  return (
    <div className={styles.qRw} role="img" aria-label={`${t('ring_l')}: ${value}%`}>
      <svg viewBox="0 0 124 124" aria-hidden="true">
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="var(--color-grad-a)" />
            <stop offset="1" stopColor="var(--color-grad-b)" />
          </linearGradient>
        </defs>
        <circle className={styles.tr} cx="62" cy="62" r="52" fill="none" strokeWidth="12" />
        <circle
          className={styles.fg}
          cx="62"
          cy="62"
          r="52"
          fill="none"
          strokeWidth="12"
          strokeDasharray={C.toFixed(1)}
          strokeDashoffset={(C * (1 - value / 100)).toFixed(1)}
          style={{ ...cssVars({ '--c': C.toFixed(1) }), stroke: `url(#${gradId})` }}
        />
      </svg>
      <div className={styles.ct}>
        <b>
          <Num>{value}%</Num>
        </b>
        <span>{t('ring_l')}</span>
      </div>
    </div>
  );
}

/** Paired pre/post bars by cohort (value axis 0–100, LTR in both languages) or an equivalent table. */
export function PairedChart({
  data,
  groups,
  asTable,
}: {
  data: TrainingDataset;
  groups: CohortGroup[];
  asTable: boolean;
}) {
  const t = useT();
  const nm = useNames(data);
  if (asTable) {
    return (
      <div className={styles.tw} tabIndex={0} role="region" aria-label={t('d_pair')}>
        <table className={`${styles.dt} ${styles.qTv}`}>
          <thead>
            <tr>
              <th scope="col">{t('th_c')}</th>
              <th scope="col">{t('c_part')}</th>
              <th scope="col">{t('pre_f')}</th>
              <th scope="col">{t('post_f')}</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.c}>
                <td className={styles.first} data-l={t('th_c')}>
                  {nm.cohort(g.c)}
                </td>
                <td data-l={t('c_part')}>
                  <Num>{g.n}</Num>
                </td>
                <td data-l={t('pre_f')}>{g.pre === null ? '—' : <Num>{g.pre}</Num>}</td>
                <td data-l={t('post_f')}>
                  {g.post === null ? <span className={styles.dim}>{t('na_post')}</span> : <Num>{g.post}</Num>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <>
      <div className={styles.qPc2}>
        <div className={styles.qAx} aria-hidden="true">
          {[100, 75, 50, 25, 0].map((v) => (
            <span key={v}>{v}</span>
          ))}
        </div>
        <div className={styles.qPl}>
          {groups.map((g, i) => (
            <div
              key={g.c}
              className={styles.qGp}
              tabIndex={0}
              role="img"
              aria-label={`${nm.cohort(g.c)}: ${t('pre')} ${g.pre ?? '—'}, ${t('post')} ${g.post ?? '—'}`}
              data-tt={tipAttr(
                nm.cohort(g.c),
                [
                  [t('pre_f'), g.pre ?? '—'],
                  [t('post_f'), g.post ?? t('na_post')],
                  [t('c_part'), g.n],
                ],
                t('tip_f'),
              )}
            >
              {g.pre === null ? null : (
                <div
                  className={styles.b}
                  style={{ ...cssVars({ '--h': `${g.pre}%` }), animationDelay: `${i * 90}ms` }}
                >
                  <em>{g.pre}</em>
                </div>
              )}
              {g.post === null ? (
                g.pre === null ? null : (
                  <div
                    className={`${styles.b} ${styles.na}`}
                    style={{ animationDelay: `${i * 90 + 60}ms` }}
                  />
                )
              ) : (
                <div
                  className={`${styles.b} ${styles.po}`}
                  style={{ ...cssVars({ '--h': `${g.post}%` }), animationDelay: `${i * 90 + 60}ms` }}
                >
                  <em>{g.post}</em>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
      <div className={styles.qXl}>
        <span />
        <div>
          {groups.map((g) => (
            <span key={g.c}>{nm.cohort(g.c)}</span>
          ))}
        </div>
      </div>
    </>
  );
}

/** Legend for before/after markers (hollow = pre, filled = post). */
export function DumbbellLegend() {
  const t = useT();
  return (
    <span className={styles.qLeg2}>
      <span>
        <i
          style={{
            background: 'var(--color-surface)',
            border: '3px solid var(--g)',
            boxShadow: '0 0 0 1px var(--color-pre-outline)',
            borderRadius: '50%',
            width: 12,
            height: 12,
          }}
        />
        {t('pre')}
      </span>
      <span className={styles.po}>
        <i style={{ borderRadius: '50%' }} />
        {t('post')}
      </span>
    </span>
  );
}

export interface DumbbellRow {
  key: string;
  label: ReactNode;
  tipLabel: string;
  sub?: string;
  to?: string;
  pre: number | null;
  post: number | null;
}

/** Before/after per row on a fixed 0–100 axis. Missing post → single hollow marker + text in the tooltip. */
export function Dumbbell({ rows }: { rows: DumbbellRow[] }) {
  const t = useT();
  return (
    <>
      <div className={styles.qDb} role="list">
        {rows.map((r) => {
          const has = r.pre !== null || r.post !== null;
          const lo = Math.min(r.pre ?? 101, r.post ?? 101);
          const hi = Math.max(r.pre ?? -1, r.post ?? -1);
          return (
            <div
              key={r.key}
              className={`${styles.qDbr} ${styles.w}`}
              role="listitem"
              tabIndex={0}
              data-tt={tipAttr(
                r.tipLabel,
                [
                  [t('pre_f'), r.pre ?? '—'],
                  [t('post_f'), r.post ?? t('na_post')],
                ],
                t('tip_f'),
              )}
            >
              <div className={styles.lb}>
                {r.to ? (
                  <Link className={styles.lb} to={r.to}>
                    {r.label}
                  </Link>
                ) : (
                  r.label
                )}
                {r.sub ? <small>{r.sub}</small> : null}
              </div>
              <div className={styles.qTk} aria-hidden="true">
                {r.pre !== null && r.post !== null ? (
                  <span
                    className={styles.sg2}
                    style={{ insetInlineStart: 'auto', left: `${lo}%`, width: `${hi - lo}%` }}
                  />
                ) : null}
                {r.pre !== null ? (
                  <span
                    className={`${styles.d}${r.post === null ? ` ${styles.one}` : ''}`}
                    style={{ left: `${r.pre}%` }}
                  />
                ) : null}
                {r.post !== null ? (
                  <span className={`${styles.d} ${styles.po}`} style={{ left: `${r.post}%` }} />
                ) : null}
              </div>
              <div className={styles.vl}>
                {has ? (
                  <>
                    {r.pre === null ? '—' : <Num>{r.pre}</Num>}
                    <i>→</i>
                    {r.post === null ? '—' : <Num>{r.post}</Num>}
                  </>
                ) : (
                  '—'
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className={`${styles.qAxl} ${styles.w}`} aria-hidden="true">
        <span />
        <div>
          <span>0</span>
          <span>50</span>
          <span>100</span>
        </div>
        <span />
      </div>
    </>
  );
}

export function Skills({ list, data }: { list: SkillScore[]; data: TrainingDataset }) {
  const t = useT();
  const nm = useNames(data);
  return (
    <>
      <div className={styles.qSk}>
        {list.map((s, i) => (
          <div
            key={s.k}
            className={styles.qSkr}
            tabIndex={0}
            data-tt={tipAttr(
              nm.skill(s.k),
              [
                [t('pre'), s.pre ?? '—'],
                [t('post'), s.post ?? '—'],
              ],
              t('tip_f'),
            )}
          >
            <div className={styles.t}>
              <span>{nm.skill(s.k)}</span>
              <span className={styles.vv}>
                {s.pre === null ? '—' : <Num>{s.pre}</Num>}
                {s.post === null ? null : (
                  <>
                    {' → '}
                    <b>
                      <Num>{s.post}</Num>
                    </b>
                  </>
                )}
              </span>
            </div>
            <div
              className={styles.qSb}
              role="img"
              aria-label={`${nm.skill(s.k)}: ${s.pre ?? '—'} → ${s.post ?? '—'}`}
            >
              <span
                className={styles.a}
                style={{ ...cssVars({ '--pre': `${s.pre ?? 0}%` }), animationDelay: `${i * 80}ms` }}
              />
              <span
                className={styles.z}
                style={{ ...cssVars({ '--post': `${s.post ?? 0}%` }), animationDelay: `${i * 80 + 60}ms` }}
              />
            </div>
          </div>
        ))}
      </div>
      <p className={styles.qSkN}>{t('sk_n')}</p>
    </>
  );
}

export function ActivityList({
  events,
  max,
  data,
}: {
  events: ActivityEvent[];
  max: number;
  data: TrainingDataset;
}) {
  const t = useT();
  const nm = useNames(data);
  if (!events.length)
    return (
      <div className={styles.empty} style={{ padding: 16 }}>
        <b>{t('d_ev0')}</b>
        <p>{t('d_ev0s')}</p>
      </div>
    );
  return (
    <ul className={styles.qAct}>
      {events.slice(0, max).map((v) => {
        const post = v.t === 'post';
        return (
          <li key={`${v.e.pid}-${v.e.prog}-${v.t}`}>
            <span className={`${styles.ai2}${post ? ` ${styles.gd}` : ''}`} aria-hidden="true">
              <TIcon name={post ? 'assessments' : 'clock'} />
            </span>
            <div className={styles.tx}>
              <b>{t(post ? 'a_post' : 'a_pre')}</b>
              <span>
                <Link to={paths.participant(v.e.pid)} style={{ color: 'var(--d)', fontWeight: 600 }}>
                  <Ltr>{v.e.pid}</Ltr>
                </Link>{' '}
                · {nm.cohort(v.e.coh)}
              </span>
            </div>
            <time dateTime={v.d}>
              <Num>{v.d}</Num>
            </time>
          </li>
        );
      })}
    </ul>
  );
}
