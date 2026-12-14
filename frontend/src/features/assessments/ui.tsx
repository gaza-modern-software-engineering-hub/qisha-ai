import { useEffect, useRef, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { TIcon } from '../training/icons';
import { Num, Pair, useLang } from '../training/ui';
import tstyles from '../training/Training.module.css';
import { fmt, signed } from './model';
import { paths } from './paths';
import type {
  AssessmentDataset,
  AssessmentProgram,
  AssessmentStatus,
  AssessmentType,
  CohortKey,
  SimState,
  SkillKey,
} from './types';
import styles from './Assessments.module.css';

export { Num, Pair, tstyles, styles };

export interface ViewProps {
  data: AssessmentDataset;
  /** Simulated condition, owned by the host (development preview). */
  sim: SimState;
  onRetry: () => void;
}

/** Translator bound to the `assessments` namespace. */
export function useA() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`assessments.${key}`, values) : t(`assessments.${key}`);
}

/** Localised names for the synthetic fixtures. */
export function useNames(data: AssessmentDataset) {
  const lang = useLang();
  const i = lang === 'ar' ? 1 : 0;
  return {
    lang,
    program: (p: AssessmentProgram) => (lang === 'ar' ? p.ar : p.en),
    programById: (id: string) => {
      const p = data.programs.find((x) => x.id === id);
      return p ? (lang === 'ar' ? p.ar : p.en) : id;
    },
    cohort: (c: CohortKey) => data.cohorts[c].names[i],
    skill: (k: SkillKey) => data.skills[k][i],
  };
}

/** "3 pairs" with the Arabic dual / few / many forms. */
export function usePairs() {
  const t = useA();
  const lang = useLang();
  return (n: number) => {
    if (lang === 'ar') {
      if (n === 1) return t('np_one');
      if (n === 2) return t('np_two');
      return t(n >= 3 && n <= 10 ? 'np_few' : 'np_other', { n });
    }
    return n === 1 ? t('np_one') : t('np_other', { n });
  };
}

/** Score or "—". A missing score is never rendered as 0. */
export function Score({ v }: { v: number | null }) {
  const t = useA();
  return v === null ? (
    <>
      <span aria-hidden="true">—</span>
      <span className={tstyles.sr}>{t('d_nos')}</span>
    </>
  ) : (
    <Num>{fmt(v)}</Num>
  );
}

/** Rounded "pre → post" pair (the arrow mirrors in RTL through the shared Pair component). */
export const PrePost = ({ a, b }: { a: number | null; b: number | null }) => (
  <Pair a={a === null ? null : fmt(a)} b={b === null ? null : fmt(b)} />
);

/** Descriptive change: sign + number + pts, with an arrow. Null (missing data) renders nothing. */
export function ChangeChip({ d, large }: { d: number | null; large?: boolean }) {
  const t = useA();
  if (d === null) return null;
  const rounded = fmt(d);
  const kind = rounded > 0 ? '' : rounded < 0 ? styles.dn : styles.z;
  const icon = rounded > 0 ? 'up' : rounded < 0 ? 'down' : 'minus';
  return (
    <span className={`${styles.chg} ${kind} ${large ? styles.lg : ''}`}>
      <TIcon name={icon} />
      <Num>{signed(rounded)}</Num> {t('pts', { count: Math.abs(rounded) })}
    </span>
  );
}

export function TypeChip({ type }: { type: AssessmentType }) {
  const t = useA();
  return (
    <span className={tstyles.chip}>
      <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" style={{ marginInlineEnd: 6 }}>
        <circle
          cx="5"
          cy="5"
          r="4"
          fill={type === 'pre' ? 'var(--color-pre)' : 'var(--color-post)'}
          stroke={type === 'pre' ? 'var(--color-pre-outline)' : 'none'}
        />
      </svg>
      {t(type === 'pre' ? 'pre_f' : 'post_f')}
    </span>
  );
}

export function AStatus({ st }: { st: AssessmentStatus }) {
  const t = useA();
  const cls = { done: tstyles.done, wait: tstyles.up, sched: tstyles.draft }[st];
  const icon = { done: 'check', wait: 'clock', sched: 'dash' }[st];
  return (
    <span className={`${tstyles.qSt} ${cls}`}>
      <TIcon name={icon} />
      {t(`a_s_${st}`)}
    </span>
  );
}

export function Legend() {
  const t = useA();
  return (
    <span className={styles.legend}>
      <span className={styles.g}>
        <i />
        {t('pre_f')}
      </span>
      <span className={styles.n}>
        <i />
        {t('post_f')}
      </span>
    </span>
  );
}

/**
 * Keeps the active link of a horizontally scrollable tab strip in view (narrow screens, RTL too).
 * Scrolls only the strip (never the page); the same maths works in LTR and RTL.
 */
export function useCenterActive(ref: RefObject<HTMLElement | null>, dep: unknown) {
  useEffect(() => {
    const center = () => {
      const nav = ref.current;
      const active = nav?.querySelector<HTMLElement>('[aria-current="page"]');
      if (!nav || !active) return;
      const n = nav.getBoundingClientRect();
      const r = active.getBoundingClientRect();
      nav.scrollLeft += r.left + r.width / 2 - (n.left + n.width / 2);
    };
    center();
    // Web fonts change the tab widths after the first paint: centre again once they are ready.
    void document.fonts?.ready.then(center);
  }, [ref, dep]);
}

export type SectionId = 'overview' | 'skills' | 'history' | 'compare';

/** Section navigation: links (not tabs), the current one carries aria-current="page". */
export function SectionTabs({
  current,
  history,
  compare,
}: {
  current: SectionId;
  history: string;
  compare: string;
}) {
  const t = useA();
  const ref = useRef<HTMLElement>(null);
  useCenterActive(ref, current);
  const items: { id: SectionId; to: string; label: string; icon: string }[] = [
    { id: 'overview', to: paths.overview(), label: t('tb_ov'), icon: 'assessments' },
    { id: 'skills', to: paths.skills(), label: t('tb_sk'), icon: 'target' },
    { id: 'history', to: history, label: t('tb_hi'), icon: 'clock' },
    { id: 'compare', to: compare, label: t('tb_cm'), icon: 'layers' },
  ];
  return (
    <nav ref={ref} className={styles.tabs} aria-label={t('a_tabs')}>
      {items.map((x) => (
        <Link key={x.id} to={x.to} aria-current={x.id === current ? 'page' : undefined}>
          <TIcon name={x.icon} />
          {x.label}
        </Link>
      ))}
    </nav>
  );
}

export const NonCausal = ({ style }: { style?: React.CSSProperties }) => {
  const t = useA();
  return (
    <div className={`${tstyles.note} ${tstyles.bl}`} style={style}>
      <TIcon name="info" />
      <span>{t('noncausal')}</span>
    </div>
  );
};
