import { StateBox } from './shared';
import { useEffect, useRef, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import { useGov, type TFn } from './context';
import { SENS } from './fixtures/data';
import {
  KIND_ICON,
  KIND_LABEL,
  LEVEL_ICON,
  LEVEL_LABEL,
  SENS_ICON,
  STATUS_ICON,
  STATUS_LABEL,
} from './fixtures/vocab';
import { GOV_VIEWS, hasActiveFilters, paginate, sortRows } from './model';
import { GV_BASE, gvPath } from './paths';
import { tstyles, useCenterActive } from './shared';
import type { DecisionKind, Drawer, GovView, KindKey, LevelKey, SensKey, StatusKey } from './types';
import g from './Governance.module.css';

export { g, tstyles };

export const cssVars = (v: Record<string, string | number>) => v as React.CSSProperties;

/* ---------- icons: Governance-only glyphs, otherwise the shared TIcon set ---------- */
const OWN: Record<string, string> = {
  flag: '<path d="M6 21V4M6 5h11l-2 4 2 4H6"/>',
  check2: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.8 2.8L16 9.5"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3M14 9l2 2"/>',
  db: '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6"/>',
  building: '<path d="M4 21V5l8-2 8 2v16M4 21h16M9 9h2M13 9h2M9 13h2M13 13h2M10 21v-4h4v4"/>',
  history: '<path d="M4 12a8 8 0 108-8 8 8 0 00-6 2.7L4 9"/><path d="M4 4v5h5M12 8v4l3 2"/>',
  link: '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
  doc: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M13.5 6.5l4 4"/>',
  back: '<path d="M10 6l-6 6 6 6M4 12h16"/>',
  fwd: '<path d="M14 6l6 6-6 6M20 12H4"/>',
  users:
    '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5"/><circle cx="17.5" cy="9" r="2.5"/><path d="M17 14.6c2.6.2 4.2 1.8 4.5 4.4"/>',
  cols: '<path d="M5 20V12M12 20V5M19 20v-6"/>',
};
export function GIcon({ name }: { name: string }) {
  const p = OWN[name];
  if (!p) return <TIcon name={name} />;
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      dangerouslySetInnerHTML={{ __html: p }}
    />
  );
}

/* ---------- small pieces ---------- */
export const Bd = ({ children }: { children: ReactNode }) => (
  <bdi dir="ltr" className={g.num}>
    {children}
  </bdi>
);
export const Num = Bd;
export function Fr({ a, b }: { a: number; b: number }) {
  const { partial, insufficient } = useGov();
  if (partial || insufficient) return <Missing />;
  return (
    <Bd>
      {a}/{b}
    </Bd>
  );
}
export const Missing = () => {
  const { t } = useGov();
  return <span className={g.mut}>{t('nrec')}</span>;
};

export function StatusChip({ k, label }: { k: StatusKey; label?: string }) {
  const { lang } = useGov();
  const l = label ?? STATUS_LABEL[k][lang === 'ar' ? 1 : 0];
  return (
    <span className={`${g.st} ${g[`k-${k}`]}`} data-status={k}>
      <GIcon name={STATUS_ICON[k]} />
      <span>{l}</span>
    </span>
  );
}
export function KindChip({ k }: { k: KindKey }) {
  const { lang } = useGov();
  return (
    <span className={`${g.kd} ${g[`k-${k}`]}`}>
      <GIcon name={KIND_ICON[k]} />
      <span>{KIND_LABEL[k][lang === 'ar' ? 1 : 0]}</span>
    </span>
  );
}
export function SimChip({ sim = false }: { sim?: boolean }) {
  const { t } = useGov();
  return (
    <span className={`${g.kd} ${g[sim ? 'k-sim' : 'k-ill']}`}>
      <GIcon name="flask" />
      <span>{t(sim ? 'c_sim' : 'c_syn')}</span>
    </span>
  );
}
export function SensChip({ k }: { k: SensKey | null }) {
  const { t, tx } = useGov();
  if (!k)
    return (
      <span className={`${g.sn2} ${g['k-none']}`}>
        <GIcon name="gear" />
        <span>{t('sn_none')}</span>
      </span>
    );
  return (
    <span className={`${g.sn2} ${g[`k-${k}`]}`}>
      <GIcon name={SENS_ICON[k]} />
      <span>{tx(SENS[k])}</span>
    </span>
  );
}
export function LevelChip({ l }: { l: LevelKey }) {
  const { lang } = useGov();
  return (
    <span className={`${g.lv} ${g[`l-${l}`]}`} data-level={l}>
      <GIcon name={LEVEL_ICON[l]} />
      <span>{LEVEL_LABEL[l][lang === 'ar' ? 1 : 0]}</span>
    </span>
  );
}
export function RestrictedChip() {
  const { t } = useGov();
  return (
    <span className={g.rs}>
      <GIcon name="lock" />
      {t('c_rs')}
    </span>
  );
}

export function Banner({
  tone = 'info',
  icon,
  title,
  children,
}: {
  tone?: 'info' | 'warn' | 'lock';
  icon: string;
  title: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className={`${g.ban} ${tone === 'warn' ? g.warn : tone === 'lock' ? g.lock : ''}`} role="note">
      <GIcon name={icon} />
      <div>
        <b>{title}</b>
        {children ? <p>{children}</p> : null}
      </div>
    </div>
  );
}

export function Kpis({
  items,
}: {
  items: { icon: string; label: string; value: ReactNode; sub: ReactNode }[];
}) {
  const { insufficient, t } = useGov();
  return (
    <div className={g.kp} role="list">
      {items.map((k, i) => (
        <div key={i} className={`${tstyles.card} ${g.kpi}`} role="listitem">
          <span className={g.ki}>
            <GIcon name={k.icon} />
          </span>
          <div className={g.kb}>
            <div className={g.kl}>{k.label}</div>
            <div className={g.kv}>{insufficient ? '—' : k.value}</div>
            <div className={g.ks2}>{insufficient ? t('ins_sub') : k.sub}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function Section({
  id,
  title,
  sub,
  right,
  children,
  hl,
  needsData,
}: {
  id: string;
  title: ReactNode;
  sub?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  hl?: boolean;
  /** Handoff: in the insufficient-information state this section's content is replaced, not estimated. */
  needsData?: boolean;
}) {
  const { insufficient } = useGov();
  return (
    <section
      className={`${tstyles.card} ${g.sec} ${hl ? g.hl : ''}`}
      aria-labelledby={`gv-h-${id}`}
      id={`gv-s-${id}`}
    >
      <div className={g.ct}>
        <div>
          <h2 id={`gv-h-${id}`}>{title}</h2>
          {sub ? <p>{sub}</p> : null}
        </div>
        {right}
      </div>
      {needsData && insufficient ? <InsufBox /> : children}
    </section>
  );
}

export function Accordion({
  id,
  summary,
  children,
}: {
  id: string;
  summary: ReactNode;
  children: ReactNode;
}) {
  const { state, dispatch } = useGov();
  return (
    <details
      className={g.acc}
      open={!!state.open[id]}
      onToggle={(e) => {
        const o = (e.currentTarget as HTMLDetailsElement).open;
        if (o !== !!state.open[id]) dispatch({ type: 'open', id, v: o });
      }}
    >
      <summary>
        {summary}
        <span className={g.cv}>
          <TIcon name="down2" />
        </span>
      </summary>
      <div className={g.ab}>{children}</div>
    </details>
  );
}

export function Steps({ items }: { items: readonly (readonly [string, string, StatusKey])[] }) {
  const { lang, t } = useGov();
  return (
    <ol className={g.steps} aria-label={t('c_steps')}>
      {items.map((s, i) => (
        <li key={i} className={g[`k-${s[2]}`]}>
          <span className={g.sn} aria-hidden="true">
            {i + 1}
          </span>
          <div>
            <b>{lang === 'ar' ? s[1] : s[0]}</b>
            <div>
              <StatusChip k={s[2]} />
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function DList({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <dl className={g.dl}>
      {rows.map((r, i) => (
        <div key={i}>
          <dt>{r[0]}</dt>
          <dd>{r[1]}</dd>
        </div>
      ))}
    </dl>
  );
}

export function InsufBox() {
  const { t } = useGov();
  return <StateBox kind="nd" title={t('st_i_t')} body={t('st_i_s')} />;
}

export function Mini({ items }: { items: { label: ReactNode; value: ReactNode; sub?: ReactNode }[] }) {
  const { insufficient } = useGov();
  if (insufficient) return <InsufBox />;
  return (
    <div className={g.mini} role="list">
      {items.map((m, i) => (
        <div key={i} role="listitem">
          <b className={g.num}>{m.value}</b>
          <span>{m.label}</span>
          {m.sub ? <small>{m.sub}</small> : null}
        </div>
      ))}
    </div>
  );
}

/** Bar row: label, proportional bar, value. The value is always printed, so the bar is never the only signal. */
export function HBar({ label, pct, value }: { label: ReactNode; pct: number; value: ReactNode }) {
  return (
    <div
      className={g.row}
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(120px,36%) 1fr auto',
        gap: 10,
        alignItems: 'center',
      }}
    >
      <span style={{ fontSize: 13 }}>{label}</span>
      <span
        aria-hidden="true"
        style={{
          blockSize: 8,
          borderRadius: 8,
          background: 'var(--color-support-2)',
          overflow: 'hidden',
          display: 'block',
        }}
      >
        <i
          style={{
            display: 'block',
            blockSize: '100%',
            inlineSize: `${Math.max(0, Math.min(100, pct))}%`,
            background: 'var(--color-primary)',
          }}
        />
      </span>
      <b className={g.num} style={{ fontSize: 13 }}>
        {value}
      </b>
    </div>
  );
}

export function Seg({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: [string, string][];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className={g.seg} role="group" aria-label={label}>
      {options.map(([v, l]) => (
        <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(v)}>
          {l}
        </button>
      ))}
    </div>
  );
}

export function Sel({
  id,
  label,
  value,
  onChange,
  options,
  disabled,
  ariaLabel,
}: {
  id: string;
  label?: ReactNode;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
  disabled?: boolean;
  ariaLabel?: string;
}) {
  return (
    <div className={g.f}>
      {label ? (
        <label className={g.lb} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <span className={tstyles.qSel}>
        <select
          id={id}
          value={value}
          disabled={disabled}
          aria-label={ariaLabel}
          onChange={(e) => onChange(e.target.value)}
        >
          {options.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}

/* ---------- filter bar ---------- */
export function SearchField({ id, placeholder }: { id: string; placeholder: string }) {
  const { t, filters, setFilter } = useGov();
  const ref = useRef<HTMLInputElement>(null);
  const q = filters.q ?? '';
  return (
    <div className={`${g.f} ${g.grow}`}>
      <label className={g.lb} htmlFor={id}>
        {t('f_q')}
      </label>
      <div className={tstyles.qFld}>
        <TIcon name="search" />
        <input
          id={id}
          ref={ref}
          type="search"
          autoComplete="off"
          placeholder={placeholder}
          value={q}
          maxLength={80}
          onChange={(e) => setFilter('q', e.target.value)}
        />
        {q ? (
          <button
            type="button"
            className={tstyles.clr}
            aria-label={t('f_clr')}
            onClick={() => {
              setFilter('q', '');
              ref.current?.focus();
            }}
          >
            <TIcon name="close" />
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function FilterBar({ children, count, total }: { children: ReactNode; count: number; total: number }) {
  const { t, filters, resetFilters, say, invalidFilters } = useGov();
  const has = hasActiveFilters(filters);
  return (
    <div className={g.fb} role="search" aria-label={t('f_l')}>
      <div className={g.fr}>
        {children}
        <div className={g.push}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            disabled={!has}
            onClick={() => {
              resetFilters();
              say(t('f_rst'));
            }}
          >
            <TIcon name="retry" />
            {t('reset')}
          </button>
        </div>
      </div>
      <div className={g.sum}>
        <span aria-live="polite">{t('f_cnt', { a: count, b: total })}</span>
        {invalidFilters.length ? (
          <span role="status" style={{ marginInlineStart: 10 }}>
            {t('f_inv')}
          </span>
        ) : null}
      </div>
    </div>
  );
}

/* ---------- generic data table: sortable headers, local scroll region, pager ---------- */
export interface Col<T> {
  k: string;
  th: ReactNode;
  v: (r: T) => ReactNode;
  s: (r: T) => string | number;
  nm?: boolean;
  /** Plain-text header used in the sort announcement. */
  name: string;
}

export function DataTable<T>({
  id,
  caption,
  cols,
  rows,
  size,
  def,
  rowKey,
}: {
  id: string;
  caption: string;
  cols: Col<T>[];
  rows: readonly T[];
  size: number;
  def: { k: string; d: 1 | -1 };
  rowKey: (r: T) => string;
}) {
  const { t, lang, state, dispatch, say } = useGov();
  const so = state.sort[id] ?? def;
  const c0 = cols.find((c) => c.k === so.k) ?? cols[0]!;
  const sorted = sortRows(rows, c0.s, so.d, lang);
  const pg = paginate(sorted, state.page[id] ?? 1, size);
  const goto = (n: number) => dispatch({ type: 'page', table: id, n });
  return (
    <>
      <div className={g.tw} tabIndex={0} role="region" aria-label={`${caption} · ${t('kb_scroll')}`}>
        <table className={g.tbl}>
          <caption>{caption}</caption>
          <thead>
            <tr>
              {cols.map((c) => {
                const on = c.k === so.k;
                return (
                  <th
                    key={c.k}
                    scope="col"
                    className={c.nm ? g.nm : undefined}
                    aria-sort={on ? (so.d > 0 ? 'ascending' : 'descending') : undefined}
                  >
                    <button
                      type="button"
                      className={g.sb}
                      onClick={() => {
                        const nd = so.k === c.k ? (so.d === 1 ? -1 : 1) : 1;
                        dispatch({ type: 'sort', table: id, k: c.k });
                        say(t('so_say', { c: c.name, d: nd > 0 ? t('so_a') : t('so_d') }));
                      }}
                    >
                      {c.th}
                      <span className={g.si}>
                        <TIcon name={on ? (so.d > 0 ? 'up' : 'down') : 'sortn'} />
                      </span>
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {pg.rows.map((r) => (
              <tr key={rowKey(r)}>
                {cols.map((c, i) =>
                  i === 0 ? (
                    <th key={c.k} scope="row">
                      {c.v(r)}
                    </th>
                  ) : (
                    <td key={c.k} className={c.nm ? g.nm : undefined}>
                      {c.v(r)}
                    </td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <nav className={g.pgr} aria-label={t('pg_l')}>
        <span className={g.pc} aria-live="polite">
          {t('pg_sh', { a: pg.from, b: pg.to, c: pg.total })}
        </span>
        <div className={g.pgs}>
          <button
            type="button"
            disabled={pg.page <= 1}
            aria-label={t('pg_p')}
            onClick={() => goto(pg.page - 1)}
          >
            <TIcon name={lang === 'ar' ? 'chevr' : 'chev'} />
          </button>
          {Array.from({ length: pg.pages }, (_, i) => (
            <button
              key={i}
              type="button"
              aria-current={i + 1 === pg.page ? 'page' : undefined}
              aria-label={t('pg_n', { n: i + 1 })}
              onClick={() => goto(i + 1)}
            >
              {i + 1}
            </button>
          ))}
          <button
            type="button"
            disabled={pg.page >= pg.pages}
            aria-label={t('pg_x')}
            onClick={() => goto(pg.page + 1)}
          >
            <TIcon name={lang === 'ar' ? 'chev' : 'chevr'} />
          </button>
        </div>
      </nav>
    </>
  );
}

/** A link-styled button that opens a detail panel. */
export function Open({
  type,
  id,
  children,
  cls,
}: {
  type: Drawer['type'];
  id: string;
  children: ReactNode;
  cls?: string;
}) {
  const { openDrawer } = useGov();
  return (
    <button
      type="button"
      className={`${g.lk} ${cls ?? ''}`}
      aria-haspopup="dialog"
      onClick={(e) => openDrawer(type, id, e.currentTarget)}
    >
      {children}
    </button>
  );
}

/* ---------- simulated review controls (local, reversible, non-persistent) ---------- */
export function DecisionChip({ id }: { id: string }) {
  const { t, state } = useGov();
  const d = state.dec[id];
  if (!d) return null;
  return (
    <span className={`${g.dec} ${g[`d-${d.d}`]}`}>
      <GIcon name={d.d === 'approve' ? 'check2' : d.d === 'defer' ? 'clock' : 'close'} />
      <span>{t(`dc_${d.d}`)}</span>
    </span>
  );
}

export function ReviewButtons({
  id,
  title,
  onAsk,
}: {
  id: string;
  title: string;
  onAsk: (kind: DecisionKind, id: string) => void;
}) {
  const { t, state, dispatch, restricted, say, notify } = useGov();
  const d = state.dec[id];
  return (
    <div className={g.rv} role="group" aria-label={t('rv_l')}>
      {d ? (
        <>
          <DecisionChip id={id} />
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            data-undo={id}
            onClick={(e) => {
              const scope: ParentNode = e.currentTarget.closest('[role="dialog"]') ?? document;
              dispatch({ type: 'undo', id });
              say(t('rv_ud'));
              window.setTimeout(() => {
                (
                  scope.querySelector<HTMLElement>(`[data-rv="${id}"]`) ??
                  document.getElementById(`gv-i-${id}`) ??
                  document.querySelector<HTMLElement>('main h1')
                )?.focus();
              }, 0);
            }}
          >
            <TIcon name="retry" />
            {t('rv_undo')}
            <span className={g.sr}> — {title}</span>
          </button>
        </>
      ) : (
        (['approve', 'defer', 'reject'] as const).map((a) => (
          <button
            key={a}
            type="button"
            className={`${tstyles.bt} ${a === 'approve' ? '' : tstyles.gh} ${tstyles.sm}`}
            aria-disabled={restricted || undefined}
            data-rv={a === 'approve' ? id : undefined}
            onClick={() => {
              if (restricted) {
                say(t('rv_res'));
                notify(t('rv_res'));
                return;
              }
              onAsk(a, id);
            }}
          >
            <GIcon name={a === 'approve' ? 'check2' : a === 'defer' ? 'clock' : 'close'} />
            {t(`ra_${a}`)}
            <span className={g.sr}> — {title}</span>
          </button>
        ))
      )}
      {restricted ? (
        <small>
          <GIcon name="lock" />
          {t('rv_res')}
        </small>
      ) : null}
    </div>
  );
}

/* ---------- tabs: seven links; arrows / Home / End follow the reading direction ---------- */
const TAB_META: Record<GovView, { key: string; icon: string }> = {
  overview: { key: 't_ov', icon: 'layers' },
  data: { key: 't_da', icon: 'db' },
  privacy: { key: 't_pr', icon: 'shield' },
  access: { key: 't_ac', icon: 'key' },
  model: { key: 't_md', icon: 'spark' },
  audit: { key: 't_au', icon: 'history' },
  policy: { key: 't_po', icon: 'doc' },
};

export function GovTabs({ current }: { current: GovView }) {
  const { t, lang } = useGov();
  const { search } = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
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
    links[n]!.focus();
    links[n]!.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  };
  void search;
  return (
    <div className={g.tabsWrap} ref={wrapRef}>
      <nav ref={navRef} className={g.tabs} aria-label={t('pv_a1')} onKeyDown={onKeyDown}>
        {GOV_VIEWS.map((v) => (
          <Link key={v} to={{ pathname: gvPath(v) }} aria-current={v === current ? 'page' : undefined}>
            <GIcon name={TAB_META[v].icon} />
            {t(TAB_META[v].key)}
          </Link>
        ))}
      </nav>
    </div>
  );
}

export { GV_BASE };
export type { TFn };
