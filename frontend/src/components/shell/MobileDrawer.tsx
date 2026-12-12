import { useEffect, useRef, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from './icons';
import styles from './Shell.module.css';

export interface MobileDrawerProps {
  /** True when the viewport uses the drawer layout (<= 900px). */
  mobile: boolean;
  open: boolean;
  onClose: () => void;
  /** Element that opened the drawer; focus returns to it on close. */
  openerRef: RefObject<HTMLElement | null>;
  id: string;
  collapsed: boolean;
  children: ReactNode;
}

const FOCUSABLE = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * The sidebar container. On wide screens it is the sticky side panel; on narrow screens it is an
 * off-canvas dialog with a scrim, focus moved in on open, Tab trapped, Escape/scrim/close dismissal
 * and focus restored to the opener.
 */
export function MobileDrawer({
  mobile,
  open,
  onClose,
  openerRef,
  id,
  collapsed,
  children,
}: MobileDrawerProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLElement>(null);
  const modal = mobile && open;

  useEffect(() => {
    if (!modal) return;
    const opener = openerRef.current;
    const first = ref.current?.querySelector<HTMLElement>('nav button');
    first?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      opener?.focus(); // return focus to the control that opened the drawer
    };
  }, [modal, onClose, openerRef]);

  const trapTab = (e: React.KeyboardEvent) => {
    if (e.key !== 'Tab' || !modal) return;
    const f = Array.from(ref.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
    if (!f.length) return;
    const [a, z] = [f[0], f[f.length - 1]];
    if (e.shiftKey && document.activeElement === a) {
      e.preventDefault();
      z.focus();
    } else if (!e.shiftKey && document.activeElement === z) {
      e.preventDefault();
      a.focus();
    }
  };

  return (
    <>
      <div className={styles.scrim} data-open={modal || undefined} onClick={onClose} aria-hidden="true" />
      <aside
        id={id}
        ref={ref}
        className={styles.side}
        data-collapsed={collapsed || undefined}
        data-open={modal || undefined}
        role={modal ? 'dialog' : undefined}
        aria-modal={modal || undefined}
        aria-label={modal ? t('shell.navLabel') : undefined}
        onKeyDown={trapTab}
      >
        <button type="button" className={styles.closeBtn} aria-label={t('shell.closeMenu')} onClick={onClose}>
          <Icon name="close" size={18} />
        </button>
        {children}
      </aside>
    </>
  );
}
