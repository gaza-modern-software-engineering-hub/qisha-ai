import {
  useEffect,
  useLayoutEffect,
  useRef,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import { useShell } from '../../components/shell/ShellContext';
import { useLang } from '../../i18n/useLang';
import type { AssessmentDataset, AssessmentRecord } from '../assessments/types';
import { isRecorded, skillScore, type EvidenceStatus } from './model';
import { SP_VIEWS, pathFor, recallRef, type SpView } from './paths';
import { assessmentPaths, tstyles, useCenterActive, useNames } from './shared';
import sp from './SkillPassport.module.css';

export { sp, tstyles };

export const cssVars = (v: Record<string, string | number>) => v as CSSProperties;

/** Translator bound to the `skillPassport` namespace. Placeholders use i18next `{{name}}`. */
export function useSp() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`skillPassport.${key}`, values) : t(`skillPassport.${key}`);
}

export const useSpNames = useNames;
export type SpNames = ReturnType<typeof useNames>;

/** Identifiers and dates are LTR isolates in both languages. */
export const Ltr = ({ children, className }: { children: ReactNode; className?: string }) => (
  <bdi dir="ltr" className={className}>
    {children}
  </bdi>
);

export function MissingCell({ label }: { label?: string }) {
  const t = useSp();
  return <span className={sp.na}>{label ?? t('nrec')}</span>;
}

/** An ISO date as an LTR isolate, or the "not recorded" placeholder: a missing date is never invented. */
export function IsoDate({ d, missing }: { d: string | null | undefined; missing?: string }) {
  if (!d) return <MissingCell label={missing} />;
  return (
    <Ltr>
      <time dateTime={d}>{d}</time>
    </Ltr>
  );
}

/** One LTR range `d1 → d2`; empty when no date exists. */
export function DateRange({ dates }: { dates: (string | null | undefined)[] }) {
  const a = dates.filter((d): d is string => !!d);
  return a.length ? <Ltr className={sp.id}>{a.join(' → ')}</Ltr> : <MissingCell />;
}

const EV_ICON: Record<EvidenceStatus, string> = {
  available: 'check',
  partial: 'pulse',
  unavailable: 'dash2',
};

/** Icon + text + outline style, so the status never relies on colour alone. */
export function EvidenceBadge({ status }: { status: EvidenceStatus }) {
  const t = useSp();
  return (
    <span className={`${sp.ev} ${sp[status]}`}>
      <TIcon name={EV_ICON[status]} />
      {t(`ev_${status}`)}
    </span>
  );
}

export type RecordKind = 'rec' | 'wait' | 'sched' | 'x';
export const recordKind = (a: AssessmentRecord | null | undefined): RecordKind => {
  if (!a) return 'x';
  if (a.status === 'done') return a.score !== null ? 'rec' : 'x';
  return a.status === 'wait' ? 'wait' : 'sched';
};

const RS: Record<RecordKind, [string, string]> = {
  rec: ['available', 'check'],
  wait: ['wait', 'clock'],
  sched: ['sched', 'cal'],
  x: ['unavailable', 'dash2'],
};

export function RecordBadge({ kind }: { kind: RecordKind }) {
  const t = useSp();
  const [cls, icon] = RS[kind];
  return (
    <span className={`${sp.ev} ${sp[cls]}`}>
      <TIcon name={icon} />
      {t(`rs_${kind}`)}
    </span>
  );
}

/** Pre = gold circle, post = navy square. A missing value is a dashed, hatched chip with text, never 0. */
export function ScoreChip({
  kind,
  value,
  note,
}: {
  kind: 'pre' | 'post';
  value: number | null;
  note?: string | null;
}) {
  const t = useSp();
  const label = t(kind === 'pre' ? 'pre_s' : 'post_s');
  if (value === null) {
    return (
      <span className={`${sp.sc} ${sp.miss}`}>
        <em>{label}</em>
        <b aria-hidden="true">—</b>
        <small>{note ?? t('nrec')}</small>
      </span>
    );
  }
  return (
    <span className={`${sp.sc} ${sp[kind]}`}>
      <i aria-hidden="true" />
      <em>{label}</em>
      <b className={sp.num}>{value}</b>
    </span>
  );
}

const signed = (n: number) => `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n)}`;

/** Post minus pre, descriptive only. Sign, arrow and text; colour carries no meaning. */
export function DifferenceChip({ diff }: { diff: number | null }) {
  const t = useSp();
  if (diff === null) return <MissingCell />;
  return (
    <span className={sp.pts}>
      <span className={sp.diff} aria-hidden="true">
        <TIcon name={diff > 0 ? 'up' : diff < 0 ? 'down' : 'minus'} />
        <span className={sp.num}>{signed(diff)}</span>
      </span>
      <small aria-hidden="true">{t('pts', { count: Math.abs(diff) })}</small>
      <span className={sp.sr}>{t('al_d', { d: signed(diff) })}</span>
    </span>
  );
}

/* ---------- responsive table ---------- */
export interface Column<R> {
  id: string;
  /** Header content (may contain a visually hidden label). */
  head: ReactNode;
  /** Plain-text label shown in the card layout. */
  label: string;
  cell: (row: R) => ReactNode;
  width?: string;
}

/** Table above 940px of container width, cards below. ARIA table roles are kept in both layouts. */
export function ResponsiveTable<R>({
  caption,
  columns,
  rows,
  rowKey,
  className,
  doc,
}: {
  caption: string;
  columns: Column<R>[];
  rows: R[];
  rowKey: (r: R) => string;
  className?: string;
  /** Document layout: switches to cards at 560px of its own width instead of 940px. */
  doc?: boolean;
}) {
  const cols = columns.map((c) => c.width ?? 'minmax(0,1fr)').join(' ');
  return (
    <div className={`${sp.rtw} ${doc ? sp.doc : ''} ${className ?? ''}`}>
      <div className={sp.rt} role="table" aria-label={caption} style={cssVars({ '--cols': cols })}>
        <div className={sp.rh} role="row">
          {columns.map((c) => (
            <div key={c.id} role="columnheader">
              {c.head}
            </div>
          ))}
        </div>
        {rows.map((r) => (
          <div key={rowKey(r)} className={sp.rr} role="row">
            {columns.map((c, i) => (
              <div key={c.id} role={i === 0 ? 'rowheader' : 'cell'} data-l={c.label}>
                {c.cell(r)}
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

/* ---------- pagination ---------- */
export function Pagination({
  page,
  pages,
  from,
  to,
  total,
  onPage,
}: {
  page: number;
  pages: number;
  from: number;
  to: number;
  total: number;
  onPage: (p: number) => void;
}) {
  const t = useSp();
  const lang = useLang();
  const prevIcon = lang === 'ar' ? 'chevr' : 'chev';
  const nextIcon = lang === 'ar' ? 'chev' : 'chevr';
  return (
    <nav className={sp.pgNav} aria-label={t('pg_l')}>
      <span className={sp.pgi} role="status">
        {t('pg_s', { a: from, b: to, n: total })}
      </span>
      <div className={sp.pg}>
        <button type="button" aria-label={t('pg_prev')} disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <TIcon name={prevIcon} />
        </button>
        {Array.from({ length: pages }, (_, i) => i + 1).map((n) => (
          <button
            key={n}
            type="button"
            aria-label={t('pg_n', { n })}
            aria-current={n === page ? 'page' : undefined}
            onClick={() => onPage(n)}
          >
            <span className={sp.num}>{n}</span>
          </button>
        ))}
        <button
          type="button"
          aria-label={t('pg_next')}
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
        >
          <TIcon name={nextIcon} />
        </button>
      </div>
    </nav>
  );
}

/* ---------- section navigation ---------- */
const TAB_META: { id: SpView; key: string; icon: string }[] = [
  { id: 'overview', key: 't_ov', icon: 'overview' },
  { id: 'passport', key: 't_ps', icon: 'passport' },
  { id: 'profile', key: 't_pf', icon: 'chart' },
  { id: 'evidence', key: 't_ev', icon: 'layers' },
  { id: 'preview', key: 't_pv', icon: 'book' },
];

/**
 * Five section links. Arrow keys / Home / End move focus between them (arrows follow the reading direction in RTL),
 * the strip scrolls horizontally on narrow screens and shows an edge fade where more tabs are hidden.
 */
export function SpTabs({ current, participantRef }: { current: SpView; participantRef: string | undefined }) {
  const t = useSp();
  const lang = useLang();
  const { search } = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const ref = participantRef ?? recallRef();
  useCenterActive(navRef, current);

  useEffect(() => {
    const nav = navRef.current;
    const wrap = wrapRef.current;
    if (!nav || !wrap) return;
    const update = () => {
      const max = nav.scrollWidth - nav.clientWidth;
      const pos = Math.abs(nav.scrollLeft);
      const more: string[] = [];
      if (max > 2) {
        if (pos > 2) more.push('start');
        if (pos < max - 2) more.push('end');
      }
      wrap.dataset.more = more.join(' ');
    };
    update();
    nav.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    void document.fonts?.ready.then(update);
    return () => {
      nav.removeEventListener('scroll', update);
      window.removeEventListener('resize', update);
    };
  }, [current]);

  const onKeyDown = (e: ReactKeyboardEvent<HTMLElement>) => {
    const links = Array.from(e.currentTarget.querySelectorAll<HTMLAnchorElement>('a'));
    const i = links.findIndex((l) => l === document.activeElement);
    if (i < 0) return;
    const rtl = lang === 'ar';
    let n = -1;
    if (e.key === 'Home') n = 0;
    else if (e.key === 'End') n = links.length - 1;
    else if (e.key === 'ArrowRight') n = i + (rtl ? -1 : 1);
    else if (e.key === 'ArrowLeft') n = i + (rtl ? 1 : -1);
    if (n < 0 || n >= links.length) return;
    e.preventDefault();
    links[n].focus();
    links[n].scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  };

  return (
    <div className={sp.tabsWrap} ref={wrapRef}>
      <nav ref={navRef} className={sp.tabs} aria-label={t('tabs')} onKeyDown={onKeyDown}>
        {TAB_META.map((x) => (
          <Link
            key={x.id}
            to={{ pathname: pathFor(x.id, ref), search: x.id === 'overview' ? search : '' }}
            aria-current={x.id === current ? 'page' : undefined}
          >
            <TIcon name={x.icon} />
            {t(x.key)}
          </Link>
        ))}
      </nav>
    </div>
  );
}
export { SP_VIEWS };

/* ---------- accessible record dialog ---------- */
export function RecordDialog({
  record,
  data,
  contextLabel,
  onClose,
}: {
  record: AssessmentRecord;
  data: AssessmentDataset;
  contextLabel: string;
  onClose: () => void;
}) {
  const t = useSp();
  const names = useNames(data);
  const { notify } = useShell();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const kind = recordKind(record);

  useLayoutEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const root = document.getElementById('root');
    const prevInert = root?.hasAttribute('inert') ?? false;
    const prevOverflow = document.body.style.overflow;
    root?.setAttribute('inert', '');
    document.body.style.overflow = 'hidden';
    titleRef.current?.focus();
    return () => {
      if (root && !prevInert) root.removeAttribute('inert');
      document.body.style.overflow = prevOverflow;
      if (opener && document.contains(opener)) opener.focus();
    };
  }, []);

  const onKeyDown = (e: ReactKeyboardEvent) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== 'Tab') return;
    // Every Tab is moved by hand: the title is focusable by script only, so the browser's own Shift+Tab
    // from the first control would skip it and leave the dialog.
    const f = Array.from(
      boxRef.current?.querySelectorAll<HTMLElement>('a[href],button:not([disabled]),[tabindex="0"]') ?? [],
    );
    if (!f.length) return;
    e.preventDefault();
    const i = f.indexOf(document.activeElement as HTMLElement);
    const step = e.shiftKey ? -1 : 1;
    const from = i === -1 && e.shiftKey ? 0 : i;
    f[(from + step + f.length) % f.length].focus();
  };

  const typeLabel = t(record.type === 'pre' ? 'pre' : 'post');
  return createPortal(
    <div
      className={`${tstyles.root} ${sp.scrim}`}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={boxRef}
        className={sp.dlg}
        role="dialog"
        aria-modal="true"
        aria-labelledby="sp-dlg-title"
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <h2 id="sp-dlg-title" ref={titleRef} tabIndex={-1}>
          {t('dg_t')} · <Ltr className={sp.id}>{record.id}</Ltr>
        </h2>
        <dl className={sp.dlgDl}>
          <div>
            <dt>{t('th_type')}</dt>
            <dd>{typeLabel}</dd>
          </div>
          <div>
            <dt>{t('th_ctx')}</dt>
            <dd>{contextLabel}</dd>
          </div>
          <div>
            <dt>{t('th_date')}</dt>
            <dd>
              <IsoDate d={record.date} />
            </dd>
          </div>
          <div>
            <dt>{t('th_score')}</dt>
            <dd>{isRecorded(record) ? <span className={sp.num}>{record.score}</span> : <MissingCell />}</dd>
          </div>
          <div>
            <dt>{t('th_st')}</dt>
            <dd>
              <RecordBadge kind={kind} />
            </dd>
          </div>
        </dl>
        <div className={sp.tx}>
          <ul aria-label={t('th_sk')}>
            {record.skills.map((s) => (
              <li key={s.key}>
                <span>{names.skill(s.key)}</span>
                <span className={sp.num}>
                  {skillScore(record, s.key) !== null ? skillScore(record, s.key) : <MissingCell />}
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className={sp.skm}>{t('dg_n', { x: record.id })}</p>
        <div className={sp.acts}>
          <Link
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            to={assessmentPaths.record(record.id)}
            onClick={() => notify(t('lk_t', { x: record.id }))}
          >
            <TIcon name="arrow" />
            {t('dg_o')}
          </Link>
          <button type="button" className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`} onClick={onClose}>
            <TIcon name="close" />
            {t('dg_c')}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/* ---------- shared states ---------- */
export function SpSkeleton() {
  const t = useSp();
  return (
    <div className={`${tstyles.card} ${sp.skel}`} role="status" aria-busy="true" aria-label={t('ld_a')}>
      {Array.from({ length: 6 }, (_, i) => (
        <i key={i} style={{ inlineSize: `${100 - (i % 3) * 12}%`, blockSize: i ? 36 : 22 }} />
      ))}
    </div>
  );
}

export const NoteList = () => {
  const t = useSp();
  return (
    <ul className={sp.notes}>
      {[1, 2, 3, 4, 5, 6].map((i) => (
        <li key={i}>
          <TIcon name="info" />
          <span>{t(`nt_${i}`)}</span>
        </li>
      ))}
    </ul>
  );
};

/** Back arrow that points the reading-direction way. */
export function BackIcon() {
  const lang = useLang();
  return (
    <span
      aria-hidden="true"
      style={{ display: 'inline-flex', transform: lang === 'en' ? 'scaleX(-1)' : undefined }}
    >
      <TIcon name="arrow" />
    </span>
  );
}

/** Controlled chart/table toggle. */
export function ViewToggle({
  value,
  onChange,
  label,
}: {
  value: 'chart' | 'table';
  onChange: (v: 'chart' | 'table') => void;
  label: string;
}) {
  const t = useSp();
  return (
    <div className={sp.seg} role="group" aria-label={label}>
      <button type="button" aria-pressed={value === 'chart'} onClick={() => onChange('chart')}>
        {t('chart_v')}
      </button>
      <button type="button" aria-pressed={value === 'table'} onClick={() => onChange('table')}>
        {t('table_v')}
      </button>
    </div>
  );
}
