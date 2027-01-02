import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon, type IconName } from '../components/shell/icons';
import { APPEARANCE_OPTIONS, type AppearancePreference } from './appearance';
import styles from './Appearance.module.css';
import { useAppearance } from './useAppearance';

const ICON: Record<AppearancePreference, IconName> = { light: 'sun', dark: 'moon', system: 'monitor' };

/**
 * Light / Dark / System selector: an icon button that opens a three-item radio menu. Reused by the application
 * shell top bar and the sign-in page. Arrow keys / Home / End move, Enter or Space chooses, Escape closes and
 * returns focus to the button.
 */
export function AppearanceMenu({ variant = 'bar' }: { variant?: 'bar' | 'onDark' }) {
  const { t } = useTranslation();
  const { preference, setPreference } = useAppearance();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const menuId = useId();

  const label = t('appearance.label');
  const current = t(`appearance.${preference}`);

  useEffect(() => {
    if (!open) return;
    const idx = Math.max(0, APPEARANCE_OPTIONS.indexOf(preference));
    itemRefs.current[idx]?.focus();
    const onPointer = (e: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', onPointer);
    return () => document.removeEventListener('pointerdown', onPointer);
  }, [open, preference]);

  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) btnRef.current?.focus();
  };

  const onMenuKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const items = itemRefs.current.filter(Boolean) as HTMLButtonElement[];
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    const go = (n: number) => {
      e.preventDefault();
      items[(n + items.length) % items.length]?.focus();
    };
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight' || e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      const forward = document.documentElement.dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
      go(i + (e.key === 'ArrowDown' || e.key === forward ? 1 : -1));
    } else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(items.length - 1);
    else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close(true);
    } else if (e.key === 'Tab') close(false);
  };

  return (
    <div ref={rootRef} className={`${styles.root} ${variant === 'onDark' ? styles.onDark : ''}`}>
      <button
        ref={btnRef}
        type="button"
        className={styles.btn}
        aria-label={`${label}: ${current}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
      >
        <Icon name={ICON[preference]} size={20} />
      </button>
      {open && (
        <div id={menuId} role="menu" aria-label={label} className={styles.menu} onKeyDown={onMenuKey}>
          {APPEARANCE_OPTIONS.map((opt, i) => (
            <button
              key={opt}
              ref={(el) => {
                itemRefs.current[i] = el;
              }}
              type="button"
              role="menuitemradio"
              aria-checked={preference === opt}
              tabIndex={-1}
              className={styles.item}
              onClick={() => {
                setPreference(opt);
                close(true);
              }}
            >
              <Icon name={ICON[opt]} size={18} />
              <span>{t(`appearance.${opt}`)}</span>
              {preference === opt && <Icon name="tick" size={16} className={styles.tick} />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
