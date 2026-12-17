import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { Locale } from '../../i18n/i18n';
import { useLocale } from '../../i18n/useLocale';
import { useReducedMotion } from '../../features/login/useReducedMotion';
import { MobileDrawer } from './MobileDrawer';
import { NAVIGATION, type NavId, type NavigationGroupConfig, type NavigationItemConfig } from './navigation';
import { ShellContext } from './ShellContext';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';
import { useMediaQuery } from './useMediaQuery';
import styles from './Shell.module.css';

export const SIDEBAR_STORAGE_KEY = 'qisha.sidebar.collapsed';

function readCollapsed(): boolean {
  try {
    const stored = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);
    if (stored === 'true' || stored === 'false') return stored === 'true';
  } catch {
    /* storage unavailable */
  }
  return window.innerWidth < 1100; // default: collapsed on narrower viewports
}

export interface AppShellProps {
  children: ReactNode;
  groups?: NavigationGroupConfig[];
  currentId?: string;
  footerNote?: string;
  /** Extra top-bar controls (notifications, user chip, …). */
  topBarTrailing?: ReactNode;
  /**
   * Called when an available entry other than the current one is chosen. The shell owns no routes:
   * the host decides what navigating means (production routes are intentionally not defined yet).
   */
  onNavigate?: (id: NavId) => void;
}

/**
 * Reusable application shell: sidebar (expanded/collapsed rail), mobile drawer, top bar, skip link
 * and a polite status region. It knows nothing about authentication or routing.
 */
export function AppShell({
  children,
  groups = NAVIGATION,
  currentId = 'overview',
  footerNote,
  topBarTrailing,
  onNavigate,
}: AppShellProps) {
  const { t } = useTranslation();
  const { setLocale } = useLocale();
  const reduced = useReducedMotion();
  const mobile = useMediaQuery('(max-width: 900px)');
  const sideId = useId();
  const menuRef = useRef<HTMLButtonElement>(null);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [fading, setFading] = useState(false);
  const [toast, setToast] = useState('');
  const toastTimer = useRef<number>(0);
  const fadeTimer = useRef<number>(0);

  useEffect(
    () => () => {
      window.clearTimeout(toastTimer.current);
      window.clearTimeout(fadeTimer.current);
    },
    [],
  );

  // Focused controls must never sit under the sticky top bar.
  useEffect(() => {
    const root = document.documentElement;
    root.style.scrollPaddingTop = '76px';
    return () => {
      root.style.scrollPaddingTop = '';
    };
  }, []);

  // The drawer only exists on narrow screens: close it when the layout switches to the wide sidebar.
  if (!mobile && drawerOpen) setDrawerOpen(false);

  const notify = useCallback((message: string) => {
    setToast(message);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(''), 2400);
  }, []);
  const api = useMemo(() => ({ notify }), [notify]);

  const toggleCollapsed = () => {
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(!c));
      } catch {
        /* preference persistence is best-effort */
      }
      return !c;
    });
  };

  const closeDrawer = useCallback(() => setDrawerOpen(false), []);

  const onSelect = (item: NavigationItemConfig) => {
    if (!item.available) notify(t('shell.unavailableToast'));
    else if (item.id !== currentId) onNavigate?.(item.id);
    closeDrawer();
  };

  const onLanguage = (locale: Locale) => {
    if (reduced) {
      setLocale(locale);
      return;
    }
    setFading(true);
    window.clearTimeout(fadeTimer.current);
    fadeTimer.current = window.setTimeout(() => {
      setLocale(locale);
      setFading(false);
    }, 180);
  };

  const skip = (e: React.MouseEvent) => {
    e.preventDefault();
    const main = document.getElementById('main');
    main?.focus({ preventScroll: true });
    main?.scrollIntoView?.({ block: 'start' });
  };

  return (
    <ShellContext.Provider value={api}>
      <div className={styles.shell} data-collapsed={collapsed || undefined} data-fading={fading || undefined}>
        <a className={styles.skip} href="#main" onClick={skip}>
          {t('shell.skip')}
        </a>
        <MobileDrawer
          id={sideId}
          mobile={mobile}
          open={drawerOpen}
          onClose={closeDrawer}
          openerRef={menuRef}
          collapsed={collapsed}
        >
          <Sidebar
            groups={groups}
            currentId={currentId}
            collapsed={collapsed}
            drawer={mobile}
            onToggleCollapsed={toggleCollapsed}
            onSelect={onSelect}
            footerNote={footerNote}
          />
        </MobileDrawer>
        <div className={styles.mainCol} inert={mobile && drawerOpen}>
          <TopBar
            menuRef={menuRef}
            menuExpanded={drawerOpen}
            menuControls={sideId}
            onOpenMenu={() => setDrawerOpen(true)}
            onLanguage={onLanguage}
            trailing={topBarTrailing}
          />
          {children}
        </div>
        <div className={styles.toast} role="status" aria-live="polite">
          {toast && <div>{toast}</div>}
        </div>
      </div>
    </ShellContext.Provider>
  );
}
