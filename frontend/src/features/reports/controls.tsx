import {
  useEffect,
  useLayoutEffect,
  useRef,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Link, useLocation } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import { useLang } from '../../i18n/useLang';
import { RP_VIEWS, rpPaths } from './paths';
import { useCenterActive } from './shared';
import type { ReportView } from './types';
import { rp, tstyles, useRpT } from './ui';

const TAB_META: Record<ReportView, { key: string; icon: string }> = {
  overview: { key: 't_ov', icon: 'overview' },
  config: { key: 't_cf', icon: 'sliders' },
  training: { key: 't_tr', icon: 'target' },
  skills: { key: 't_sk', icon: 'chart' },
  institution: { key: 't_in', icon: 'reports' },
  document: { key: 't_pv', icon: 'book' },
};

/**
 * Six section links. Arrow keys / Home / End move focus between them (arrows follow the reading direction in RTL);
 * the strip scrolls horizontally on narrow screens and shows an edge fade where more tabs are hidden.
 */
export function RpTabs({ current }: { current: ReportView }) {
  const t = useRpT();
  const lang = useLang();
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
    links[n].focus();
    links[n].scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  };

  return (
    <div className={rp.tabsWrap} ref={wrapRef}>
      <nav ref={navRef} className={rp.tabs} aria-label={t('tabs')} onKeyDown={onKeyDown}>
        {RP_VIEWS.map((v) => (
          <Link
            key={v}
            to={{ pathname: rpPaths[v], search: v === 'overview' || v === 'config' ? search : '' }}
            aria-current={v === current ? 'page' : undefined}
          >
            <TIcon name={TAB_META[v].icon} />
            {t(TAB_META[v].key)}
          </Link>
        ))}
      </nav>
    </div>
  );
}

/**
 * Accessible confirm dialog: focus moves to the title, Tab is trapped, Escape closes, the page behind is inert and focus
 * returns to the opener. Every Tab is moved by hand because the title is focusable by script only.
 */
export function ConfirmDialog({
  title,
  body,
  confirm,
  cancel,
  onConfirm,
  onClose,
}: {
  title: string;
  body: ReactNode;
  confirm: string;
  cancel: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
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

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== 'Tab') return;
    const f = Array.from(
      boxRef.current?.querySelectorAll<HTMLElement>('a[href],button:not([disabled])') ?? [],
    );
    if (!f.length) return;
    e.preventDefault();
    const i = f.indexOf(document.activeElement as HTMLElement);
    const step = e.shiftKey ? -1 : 1;
    const from = i === -1 && e.shiftKey ? 0 : i;
    f[(from + step + f.length) % f.length].focus();
  };
  // Document-level so Escape and the Tab trap work even when focus has fallen back to <body>.
  useEffect(() => {
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  });

  return createPortal(
    <div
      className={`${tstyles.root} ${rp.scrim}`}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={boxRef}
        className={rp.dlg}
        role="dialog"
        aria-modal="true"
        aria-labelledby="rp-dlg-title"
        aria-describedby="rp-dlg-body"
        tabIndex={-1}
      >
        <h2 id="rp-dlg-title" ref={titleRef} tabIndex={-1}>
          {title}
        </h2>
        <p id="rp-dlg-body">{body}</p>
        <div className={rp.acts}>
          <button type="button" className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} onClick={onClose}>
            <TIcon name="close" />
            {cancel}
          </button>
          <button type="button" className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`} onClick={onConfirm}>
            <TIcon name="retry" />
            {confirm}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** Chip used for sample statuses and flags. */
export function Chip({
  tone,
  icon,
  children,
}: {
  tone?: 'rv' | 'pt' | 'ua' | 'smp' | 'dr';
  icon?: string;
  children: ReactNode;
}) {
  return (
    <span className={`${rp.chip} ${tone ? rp[`k_${tone}`] : ''}`}>
      {icon ? <TIcon name={icon} /> : null}
      {children}
    </span>
  );
}
