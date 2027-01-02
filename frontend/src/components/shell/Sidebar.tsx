import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LOGO_SIZES, Logo } from '../brand/Logo';
import { Icon } from './icons';
import { NavigationGroup } from './NavigationGroup';
import { NavigationItem } from './NavigationItem';
import { NAVIGATION, type NavigationGroupConfig, type NavigationItemConfig } from './navigation';
import styles from './Shell.module.css';

export interface SidebarProps {
  groups?: NavigationGroupConfig[];
  currentId: string;
  collapsed: boolean;
  /** True when the sidebar is shown as the mobile drawer (the collapsed rail never applies there). */
  drawer: boolean;
  onToggleCollapsed: () => void;
  onSelect: (item: NavigationItemConfig) => void;
  footerNote?: string;
}

interface RailTip {
  label: string;
  top: number;
  left: number;
  target: HTMLElement;
}

export function Sidebar({
  groups = NAVIGATION,
  currentId,
  collapsed,
  drawer,
  onToggleCollapsed,
  onSelect,
  footerNote,
}: SidebarProps) {
  const { t, i18n } = useTranslation();
  const tipId = useId();
  const navRef = useRef<HTMLElement>(null);
  const timer = useRef<number>(0);
  const [tip, setTip] = useState<RailTip | null>(null);
  const [tipSize, setTipSize] = useState<{ w: number; h: number } | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const rail = collapsed && !drawer;

  const hideTip = useCallback(() => {
    window.clearTimeout(timer.current);
    setTip(null);
    setTipSize(null);
  }, []);

  const showTip = useCallback(
    (el: HTMLElement, label: string, delay: number) => {
      window.clearTimeout(timer.current);
      if (!rail) return;
      timer.current = window.setTimeout(() => {
        const r = el.getBoundingClientRect();
        setTipSize(null);
        setTip({
          label,
          target: el,
          top: r.top + r.height / 2,
          left: i18n.dir() === 'rtl' ? r.left : r.right,
        });
      }, delay);
    },
    [rail, i18n],
  );

  // Measure the tooltip once rendered so it is centred beside the icon (mirrored in RTL).
  useEffect(() => {
    if (tip && tipRef.current && !tipSize)
      setTipSize({ w: tipRef.current.offsetWidth, h: tipRef.current.offsetHeight });
  }, [tip, tipSize]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && hideTip();
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      window.clearTimeout(timer.current);
    };
  }, [hideTip]);

  // Fade masks appear only when more content exists in that direction.
  const updateFade = useCallback(() => {
    const n = navRef.current;
    if (!n) return;
    n.style.setProperty('--ft', n.scrollTop > 4 ? '12px' : '0px');
    n.style.setProperty('--fb', n.scrollHeight - n.clientHeight - n.scrollTop > 4 ? '12px' : '0px');
  }, []);
  useEffect(() => {
    updateFade();
    window.addEventListener('resize', updateFade);
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(updateFade);
    if (navRef.current) ro?.observe(navRef.current);
    return () => {
      window.removeEventListener('resize', updateFade);
      ro?.disconnect();
    };
  }, [updateFade]);

  const rtl = i18n.dir() === 'rtl';
  const tipStyle =
    tip && tipSize
      ? {
          transform: `translate(${Math.round(rtl ? tip.left - tipSize.w - 10 : tip.left + 10)}px, ${Math.round(tip.top - tipSize.h / 2)}px)`,
          opacity: 1,
        }
      : { transform: 'translate(0,0)', opacity: 0 };

  return (
    <>
      <div className={styles.plate}>
        <Logo
          variant={rail ? 'symbol' : 'dark'}
          width={rail ? LOGO_SIZES.rail : LOGO_SIZES.sidebar}
          alt="QISHA"
        />
      </div>
      <nav
        ref={navRef}
        className={styles.nav}
        aria-label={t('shell.navLabel')}
        onScroll={() => {
          hideTip();
          updateFade();
        }}
      >
        {groups.map((g) => (
          <NavigationGroup key={g.id} label={t(`shell.groups.${g.id}`)}>
            {g.items.map((item) => (
              <NavigationItem
                key={item.id}
                item={item}
                current={item.id === currentId}
                onSelect={onSelect}
                onRailTipShow={showTip}
                onRailTipHide={hideTip}
                describedBy={tip?.target && tip.target.dataset.id === item.id ? tipId : undefined}
              />
            ))}
          </NavigationGroup>
        ))}
      </nav>
      <div className={styles.footer}>
        <button
          type="button"
          className={styles.collapseBtn}
          aria-expanded={!collapsed}
          aria-label={t(collapsed ? 'shell.expand' : 'shell.collapse')}
          onClick={() => {
            hideTip();
            onToggleCollapsed();
          }}
        >
          <Icon name="chevron" size={19} />
          <span className={styles.lbl}>{t(collapsed ? 'shell.expand' : 'shell.collapse')}</span>
        </button>
        {footerNote && <p className={styles.note}>{footerNote}</p>}
      </div>
      {/* Collapsed-rail tooltip: hover (140ms delay) and keyboard focus; hidden on blur, Esc, scroll, toggle. */}
      <div id={tipId} ref={tipRef} role="tooltip" className={styles.railTip} style={tipStyle} hidden={!tip}>
        {tip?.label}
      </div>
    </>
  );
}
