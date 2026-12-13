import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FocusEvent, PointerEvent, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { useShell } from '../../components/shell/ShellContext';
import { TIcon } from './icons';
import type { CohortId, Program, ProgramStatus, SkillId, TrainingDataset } from './types';
import styles from './Training.module.css';

export type Lang = 'ar' | 'en';

export function useT() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`training.${key}`, values) : t(`training.${key}`);
}

export function useLang(): Lang {
  const { i18n } = useTranslation();
  return i18n.language.startsWith('ar') ? 'ar' : 'en';
}

/** Localised names for the synthetic fixtures. */
export function useNames(data: TrainingDataset) {
  const lang = useLang();
  const i = lang === 'ar' ? 1 : 0;
  return {
    lang,
    program: (p: Program) => (lang === 'ar' ? p.ar : p.en),
    description: (p: Program) => (lang === 'ar' ? p.da : p.de),
    cohort: (c: CohortId) => data.cohorts[c][i],
    skill: (k: SkillId) => data.skills[k][i],
  };
}

/** Latin-digit, LTR-isolated number. */
export const Num = ({ children }: { children: ReactNode }) => <span className={styles.num}>{children}</span>;
export const Ltr = ({ children }: { children: ReactNode }) => <bdi dir="ltr">{children}</bdi>;

export function StatusBadge({ st }: { st: ProgramStatus }) {
  const t = useT();
  const icon = { active: null, done: 'check', up: 'clock', draft: 'dash' }[st];
  return (
    <span className={`${styles.qSt} ${styles[st]}`}>
      {icon ? <TIcon name={icon} /> : <i />}
      {t(`s_${st}`)}
    </span>
  );
}

/** Illustrative progress value, always exposed as an image with its value. Missing data → hatched track. */
export function Bar({ value, off }: { value: number; off?: boolean }) {
  return (
    <div
      className={`${styles.qBar}${off ? ` ${styles.off}` : ''}`}
      role="img"
      aria-label={`${value}%`}
      style={{ ['--v' as string]: `${value}%` }}
    >
      <i />
    </div>
  );
}

/** pre → post; a missing value is "—", never 0. */
export function Pair({ a, b }: { a: number | null; b: number | null }) {
  return (
    <span className={styles.arr}>
      {a === null ? '—' : <Num>{a}</Num>}
      {a === null && b === null ? null : <TIcon name="arrow" />}
      {b === null ? '—' : <Num>{b}</Num>}
    </span>
  );
}

/** Unavailable action placeholder: aria-disabled, lock icon, dashed border, explanatory toast. Never performs anything. */
export function UnavailableButton({
  label,
  tone = 'gl',
  plain,
}: {
  label: string;
  tone?: 'gl' | 'gh';
  plain?: boolean;
}) {
  const t = useT();
  const { notify } = useShell();
  return (
    <button
      type="button"
      className={`${styles.bt} ${styles[tone]} ${styles.sm} ${styles.un}`}
      aria-disabled="true"
      title={t('un')}
      onClick={() => notify(t('un'))}
    >
      <TIcon name="lock" />
      {plain ? label : `${label} · ${t('unl')}`}
    </button>
  );
}

export function StateBox({
  kind,
  prefix,
  action,
  onAction,
  title,
  body,
}: {
  kind: 'nd' | 'er';
  action?: 'retry' | 'reset';
  onAction?: () => void;
} & (
  | { prefix: string; title?: undefined; body?: undefined }
  /** Explicit copy (used by other features whose strings live in their own namespace). */
  | { title: string; body: string; prefix?: undefined }
)) {
  const t = useT();
  return (
    <div className={`${styles.card} ${styles.qState}`}>
      <div className={styles.empty} role={kind === 'er' ? 'alert' : 'status'}>
        <span className={`${styles.eic}${kind === 'er' ? ` ${styles.er}` : ''}`}>
          <TIcon name={kind === 'er' ? 'err' : 'empty'} />
        </span>
        <b>{title ?? t(`${prefix}_t`)}</b>
        <p>{body ?? t(`${prefix}_s`)}</p>
        {action ? (
          <div className={styles.row}>
            <button type="button" className={`${styles.bt} ${styles.gh} ${styles.sm}`} onClick={onAction}>
              <TIcon name={action === 'retry' ? 'retry' : 'close'} />
              {t(action)}
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function Skeleton({ kind }: { kind: 'cards' | 'table' }) {
  const t = useT();
  return (
    <div className={styles.qSk2} aria-busy="true" role="status" aria-label={t('ld_a')}>
      {kind === 'cards' ? (
        <div className={styles.qGrid} style={{ marginBlockStart: 0 }}>
          {Array.from({ length: 6 }, (_, i) => (
            <div
              key={i}
              className={`${styles.card} ${styles.qSkc} ${styles.sk}`}
              style={{ backgroundSize: '200% 100%' }}
            />
          ))}
        </div>
      ) : (
        <div className={styles.card} style={{ padding: 18, gap: 12 }}>
          {Array.from({ length: 7 }, (_, j) => (
            <div
              key={j}
              className={styles.sk}
              style={{ blockSize: j ? 36 : 20, inlineSize: `${100 - (j % 3) * 8}%` }}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function Pill() {
  const t = useT();
  return (
    <div className={styles.qPill} role="note">
      <TIcon name="info" />
      <span>
        <b>{t('pillB')}</b> {t('pillT')}
      </span>
    </div>
  );
}

/** Page hero. The h1 receives focus when the view mounts (navigation), as the handoff specifies. */
export function Hero({
  kick,
  title,
  sub,
  extra,
  side,
}: {
  kick: ReactNode;
  title: ReactNode;
  sub: ReactNode;
  extra?: ReactNode;
  side?: ReactNode;
}) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    ref.current?.focus({ preventScroll: true });
    window.scrollTo?.({ top: 0, behavior: 'auto' });
  }, []);
  return (
    <section className={`${styles.hero} ${styles.qh}`} aria-labelledby="training-h1">
      <div className={styles.hw}>
        <span className={styles.kick}>
          <i />
          <span>{kick}</span>
        </span>
        <h1 id="training-h1" ref={ref} tabIndex={-1} data-page-title>
          {title}
        </h1>
        <p>{sub}</p>
        {extra}
      </div>
      <div style={{ display: 'grid', gap: 10, justifyItems: 'start' }}>{side}</div>
    </section>
  );
}

export function Crumbs({ items }: { items: { label: ReactNode; to?: string }[] }) {
  const t = useT();
  return (
    <nav className={styles.qCrumb} aria-label={t('crumb')}>
      {items.map((x, i) =>
        x.to ? (
          <Fragment key={i}>
            <Link to={x.to}>{x.label}</Link>
            <span className={styles.sep} aria-hidden="true">
              <TIcon name="chev" />
            </span>
          </Fragment>
        ) : (
          <span key={i} className={styles.cur} aria-current="page">
            {x.label}
          </span>
        ),
      )}
    </nav>
  );
}

/* ---------- tooltip (hover and keyboard focus), driven by data-tt ---------- */
export const tipAttr = (head: string, rows: [string, string | number][], foot: string) =>
  JSON.stringify({ h: head, r: rows, f: foot });

interface TipData {
  h: string;
  r: [string, string | number][];
  f: string;
}

export function useTooltip() {
  const [tip, setTip] = useState<{ data: TipData; x: number; y: number; b: number } | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const hide = useCallback(() => setTip(null), []);
  // Keep the tooltip fully inside the viewport: centre on the target, flip below when there is no room above.
  useLayoutEffect(() => {
    const el = tipRef.current;
    if (!el || !tip) return;
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    const vw = document.documentElement.clientWidth || window.innerWidth;
    const vh = window.innerHeight;
    let top = tip.y - 8 - h;
    if (top < 8) top = tip.b + 8;
    el.style.left = `${Math.max(8, Math.min(vw - w - 8, tip.x - w / 2))}px`;
    el.style.top = `${Math.max(8, Math.min(vh - h - 8, top))}px`;
  }, [tip]);
  const show = useCallback((el: HTMLElement) => {
    const raw = el.getAttribute('data-tt');
    if (!raw) return;
    let data: TipData;
    try {
      data = JSON.parse(raw) as TipData;
    } catch {
      return;
    }
    const r = el.getBoundingClientRect();
    setTip({ data, x: r.left + r.width / 2, y: r.top, b: r.bottom });
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && hide();
    document.addEventListener('keydown', onKey);
    window.addEventListener('scroll', hide, { passive: true });
    return () => {
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', hide);
    };
  }, [hide]);
  // Touch: tap an element to open its tooltip (no hover on touch screens); tap elsewhere to close it.
  useEffect(() => {
    const onDown = (e: Event) => {
      if (!(e.target instanceof Element) || !e.target.closest('[data-tt]')) hide();
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [hide]);
  const bind = {
    onPointerOver: (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;
      const el = (e.target as HTMLElement).closest<HTMLElement>('[data-tt]');
      if (el) show(el);
    },
    onPointerOut: (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;
      const el = (e.target as HTMLElement).closest<HTMLElement>('[data-tt]');
      if (el && !el.contains(e.relatedTarget as Node | null)) hide();
    },
    // Touch / pen have no hover: a tap opens the tooltip (a tap elsewhere closes it, see the document listener).
    onPointerDown: (e: PointerEvent) => {
      if (e.pointerType !== 'touch' && e.pointerType !== 'pen') return;
      if (!(e.target instanceof Element) || e.target.closest('a,button')) return;
      const el = e.target.closest<HTMLElement>('[data-tt]');
      if (el) show(el);
    },
    onFocus: (e: FocusEvent) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>('[data-tt]');
      if (el) show(el);
    },
    onBlur: (e: FocusEvent) => {
      if ((e.target as HTMLElement).closest('[data-tt]')) hide();
    },
  };
  const node = tip ? (
    <div className={`${styles.tip} ${styles.on}`} role="tooltip" ref={tipRef}>
      <div className={styles.th}>{tip.data.h}</div>
      {tip.data.r.map((r, i) => (
        <div key={i} className={styles.tr}>
          <span>{r[0]}</span>
          <b className={styles.num}>{r[1]}</b>
        </div>
      ))}
      <div className={styles.tf}>{tip.data.f}</div>
    </div>
  ) : null;
  return { bind, node };
}
