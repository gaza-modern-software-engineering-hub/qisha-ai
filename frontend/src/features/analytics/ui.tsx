import { useId, useState, type CSSProperties, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { fmt } from '../assessments/model';
import { ChangeChip, styles as astyles } from '../assessments/ui';
import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';
import tstyles from '../training/Training.module.css';
import { TIcon } from '../training/icons';
import { Num, tipAttr, useLang } from '../training/ui';
import { MIN_PAIRS, fmt1, round1, signed1, type SampleState } from './metrics';
import styles from './Analytics.module.css';

export { Num, tipAttr, tstyles, styles, fmt1, signed1 };

export const cssVars = (v: Record<string, string | number>) => v as CSSProperties;

/** Translator bound to the `analytics` namespace. */
export function useAn() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`analytics.${key}`, values) : t(`analytics.${key}`);
}

/** Localised names for programs, cohorts and skills of the shared dataset. */
export function useAnNames(data: AssessmentDataset) {
  const lang = useLang();
  const i = lang === 'ar' ? 1 : 0;
  return {
    lang,
    program: (id: string) => {
      const p = data.programs.find((x) => x.id === id);
      return p ? (i ? p.ar : p.en) : id;
    },
    cohort: (c: CohortKey) => data.cohorts[c].names[i],
    skill: (k: SkillKey) => data.skills[k][i],
  };
}

/** "3 pairs" with proper plural categories (Arabic: dual / few / many); "No pairs" for 0. */
export function usePairs() {
  const t = useAn();
  return (n: number) => (n === 0 ? t('np0') : t('np', { count: n }));
}

/** Month labels from the user's locale (Gregorian, Latin digits): short month, and month + year for tooltips. */
export function useMonthLabel() {
  const lang = useLang();
  const loc = lang === 'ar' ? 'ar-u-nu-latn' : 'en';
  const at = (ym: string) => new Date(`${ym}-01T00:00:00Z`);
  const short = new Intl.DateTimeFormat(loc, { month: 'short', timeZone: 'UTC' });
  const long = new Intl.DateTimeFormat(loc, { month: 'long', year: 'numeric', timeZone: 'UTC' });
  return { monthLabel: (ym: string) => short.format(at(ym)), monthYear: (ym: string) => long.format(at(ym)) };
}

/** Rounded whole number or "—". The single display rule shared with Phases 06 and 07. */
export const show = (v: number | null | undefined): string =>
  v === null || v === undefined ? '—' : String(fmt(v));

export const pcent = (v: number | null): string => (v === null ? '—' : `${v}%`);

/** Sign-aware "+18" / "−3" / "0" for tooltips and tables (text only). */
export const signedText = (v: number | null): string => {
  if (v === null) return '—';
  const r = fmt(v);
  return `${r > 0 ? '+' : r < 0 ? '−' : ''}${Math.abs(r)}`;
};

/**
 * Change chip; a missing change is a hatched "—", never 0. `detail` (tables) shows one decimal; otherwise whole numbers.
 * Both are views of the same unrounded value.
 */
export function Delta({ v, detail }: { v: number | null; detail?: boolean }) {
  const t = useAn();
  if (v === null)
    return (
      <span className={styles.nb}>
        <span aria-hidden="true">—</span>
        <span className={styles.sr}>{t('np0')}</span>
      </span>
    );
  if (!detail) return <ChangeChip d={v} />;
  const r = round1(v);
  const kind = r > 0 ? '' : r < 0 ? astyles.dn : astyles.z;
  return (
    <span className={`${astyles.chg} ${kind}`}>
      <TIcon name={r > 0 ? 'up' : r < 0 ? 'down' : 'minus'} />
      <Num>{signed1(v)}</Num> {t('pts', { count: Math.abs(r) })}
    </span>
  );
}

/** Pair-count badge. Below the (illustrative) threshold it is flagged, but the value is still shown. */
export function SampleBadge({ pairs }: { pairs: number }) {
  const t = useAn();
  const pl = usePairs();
  const low = pairs < MIN_PAIRS;
  return (
    <span
      className={`${styles.nb} ${low ? styles.lo : ''}`}
      title={low ? t('lowT', { min: MIN_PAIRS }) : undefined}
    >
      {low ? <TIcon name="warn" /> : null}
      {pl(pairs)}
    </span>
  );
}

export function Seg<T extends string>({
  label,
  items,
  value,
  onChange,
}: {
  label: string;
  items: { id: T; label: string; icon?: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className={styles.seg} role="group" aria-label={label}>
      {items.map((it) => (
        <button key={it.id} type="button" aria-pressed={value === it.id} onClick={() => onChange(it.id)}>
          {it.icon ? <TIcon name={it.icon} /> : null}
          {it.label}
        </button>
      ))}
    </div>
  );
}

/**
 * Card with an optional chart ⇄ table switch (state per card). The table is a real <table>; the toggle is hidden when
 * a card has no table alternative.
 */
export function ChartCard({
  title,
  sub,
  legend,
  chart,
  table,
  right,
  foot,
  startAsTable,
}: {
  title: string;
  sub?: string;
  legend?: ReactNode;
  chart: ReactNode;
  table?: ReactNode;
  right?: ReactNode;
  foot?: ReactNode;
  startAsTable?: boolean;
}) {
  const t = useAn();
  const id = useId();
  const [asTable, setAsTable] = useState(!!startAsTable);
  const showTable = !!table && asTable;
  return (
    <section className={`${tstyles.card} ${styles.card2}`} aria-labelledby={id}>
      <div className={styles.ct}>
        <div>
          <h2 id={id}>{title}</h2>
          {sub ? <p>{sub}</p> : null}
        </div>
        {table ? (
          <Seg
            label={t('tvl')}
            value={asTable ? 'table' : 'chart'}
            onChange={(v) => setAsTable(v === 'table')}
            items={[
              { id: 'chart', label: t('chart'), icon: 'chart' },
              { id: 'table', label: t('table'), icon: 'table' },
            ]}
          />
        ) : null}
        {right}
      </div>
      {showTable ? (
        table
      ) : (
        <>
          {legend}
          {chart}
        </>
      )}
      {foot}
    </section>
  );
}

export function LegendPP({ missing, small }: { missing?: boolean; small?: boolean }) {
  const t = useAn();
  return (
    <div className={styles.lg}>
      <span className={styles.pre}>
        <i />
        {t('pre')}
      </span>
      <span className={styles.post}>
        <i />
        {t('post')}
      </span>
      {missing ? (
        <span className={styles.na}>
          <i />
          {t('np0')}
        </span>
      ) : null}
      {small ? (
        <span className={styles.lo}>
          <i />
          {t('lg_low')}
        </span>
      ) : null}
    </div>
  );
}

export const Source = ({ children }: { children: ReactNode }) => <p className={styles.src}>{children}</p>;

/** Accessible, keyboard-scrollable table. `numeric` marks right-aligned (end-aligned) columns. */
export function DataTable({
  caption,
  heads,
  rows,
  numeric = [],
}: {
  caption: string;
  heads: ReactNode[];
  rows: ReactNode[][];
  numeric?: number[];
}) {
  const t = useAn();
  return (
    <div className={styles.tw2} tabIndex={0} role="region" aria-label={`${caption} · ${t('kb_scroll')}`}>
      <table className={styles.tbl}>
        <caption>{caption}</caption>
        <thead>
          <tr>
            {heads.map((h, i) => (
              <th key={i} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri}>
              {r.map((c, i) =>
                i === 0 ? (
                  <th key={i} scope="row">
                    {c}
                  </th>
                ) : (
                  <td key={i} className={numeric.includes(i) ? styles.nm : undefined}>
                    {c}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- column chart ---------- */
export interface ColumnSeries {
  v: number | null;
  tone: 'pre' | 'post' | 'gd' | 'neg';
}
export interface ColumnGroup {
  key: string;
  label: ReactNode;
  sub?: ReactNode;
  state?: SampleState;
  flag?: ReactNode;
  series: ColumnSeries[];
  aria: string;
  tip: { head: string; rows: [string, string | number][]; foot: string };
  /** Text for the hatched "no data" block when the group has no values. */
  missingText?: string;
}

/**
 * Plain HTML/CSS column chart. One keyboard stop per group (its label carries every value and the sample size), so a
 * chart with many bars does not turn into a long tab sequence. Bars grow from the baseline; missing = hatch, never 0.
 */
export function ColumnChart({
  groups,
  max = 100,
  height = 200,
  minGroup = 58,
  label,
  reference,
}: {
  groups: ColumnGroup[];
  max?: number;
  height?: number;
  minGroup?: number;
  label: string;
  reference?: { at: number; label: string };
}) {
  const t = useAn();
  return (
    <div className={styles.scr} tabIndex={0} role="region" aria-label={`${label} · ${t('kb_scroll')}`}>
      <div
        className={styles.cc}
        style={cssVars({ '--ch': `${height}px`, '--gn': groups.length, '--gm': `${minGroup}px` })}
      >
        <div className={styles.y} aria-hidden="true">
          {[0, 1, 2, 3, 4].map((i) => (
            <span key={i} style={{ insetBlockEnd: `${i * 25}%` }}>
              {Math.round((max * i) / 4)}
            </span>
          ))}
        </div>
        <div className={styles.area}>
          {groups.map((g) => {
            const none = g.series.every((s) => s.v === null);
            return (
              <div
                key={g.key}
                className={`${styles.gp} ${g.state === 'small' ? styles.lo : ''}`}
                tabIndex={0}
                role="img"
                aria-label={g.aria}
                data-tt={tipAttr(g.tip.head, g.tip.rows, g.tip.foot)}
              >
                <div className={styles.bs}>
                  {none ? (
                    <div className={styles.miss}>{g.missingText ?? t('np0')}</div>
                  ) : (
                    g.series.map((s, i) =>
                      s.v === null ? null : (
                        <i
                          key={i}
                          className={`${styles.b} ${styles[s.tone]}`}
                          style={cssVars({ '--h': `${Math.min(100, (s.v / max) * 100)}%` })}
                        >
                          <em>{show(s.v)}</em>
                        </i>
                      ),
                    )
                  )}
                </div>
              </div>
            );
          })}
          {reference ? (
            <div className={styles.rl} style={{ insetBlockEnd: `${(reference.at / max) * 100}%` }}>
              <b>{reference.label}</b>
            </div>
          ) : null}
        </div>
        <div className={styles.labels}>
          {groups.map((g) => (
            <div key={g.key}>
              {g.label}
              {g.sub ? <small>{g.sub}</small> : null}
              {g.flag}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/* ---------- horizontal bar row ---------- */
export function HRow({
  name,
  badge,
  width,
  tone,
  value,
  reference,
  tip,
  aria,
}: {
  name: string;
  badge?: ReactNode;
  /** 0–100, or null for "no data" (hatched track, no fill). */
  width: number | null;
  tone?: 'cv';
  value: ReactNode;
  reference?: number;
  tip?: { head: string; rows: [string, string | number][]; foot: string };
  aria: string;
}) {
  return (
    <div
      className={styles.hr}
      tabIndex={0}
      role="group"
      aria-label={aria}
      data-tt={tip ? tipAttr(tip.head, tip.rows, tip.foot) : undefined}
    >
      <div className={styles.t}>
        <span>
          {name} {badge}
        </span>
        <span className={styles.vv}>{value}</span>
      </div>
      <div className={`${styles.tr} ${width === null ? styles.na : ''}`}>
        {width === null ? null : (
          <i className={`${styles.f2} ${tone ? styles[tone] : ''}`} style={cssVars({ '--w': `${width}%` })} />
        )}
        {reference !== undefined ? (
          <i className={styles.rf} style={cssVars({ '--rf': `${reference}%` })} />
        ) : null}
      </div>
    </div>
  );
}
