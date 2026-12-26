import type { ReactNode, RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { AppearanceMenu } from '../../appearance/AppearanceMenu';
import type { Locale } from '../../i18n/i18n';
import { Icon } from './icons';
import { LanguageToggle } from './LanguageToggle';
import styles from './Shell.module.css';

export interface TopBarProps {
  menuRef: RefObject<HTMLButtonElement | null>;
  menuExpanded: boolean;
  menuControls: string;
  onOpenMenu: () => void;
  onLanguage: (locale: Locale) => void;
  /** Extra controls after the language toggle (e.g. notifications, user chip). */
  trailing?: ReactNode;
}

/** Sticky top bar. The search field is read-only: search behaviour is not defined yet. */
export function TopBar({
  menuRef,
  menuExpanded,
  menuControls,
  onOpenMenu,
  onLanguage,
  trailing,
}: TopBarProps) {
  const { t } = useTranslation();
  return (
    <header className={styles.top}>
      <button
        ref={menuRef}
        type="button"
        className={`${styles.ib} ${styles.menuBtn}`}
        aria-label={t('shell.openMenu')}
        aria-controls={menuControls}
        aria-expanded={menuExpanded}
        onClick={onOpenMenu}
      >
        <Icon name="menu" size={20} />
      </button>
      <label className={styles.search}>
        <Icon name="search" size={18} />
        <span className={styles.srOnly}>{t('shell.search')}</span>
        <input type="search" readOnly placeholder={t('shell.search')} title={t('shell.search')} />
        <kbd aria-hidden="true">⌘K</kbd>
      </label>
      <div className={styles.spacer} />
      <AppearanceMenu />
      <LanguageToggle onSelect={onLanguage} />
      {trailing}
    </header>
  );
}

export function TopBarIconButton({
  label,
  icon,
  dot,
  onClick,
}: {
  label: string;
  icon: 'bell';
  dot?: boolean;
  onClick?: () => void;
}) {
  return (
    <button type="button" className={styles.ib} aria-label={label} onClick={onClick}>
      <Icon name={icon} size={20} />
      {dot && <i className={styles.dot} aria-hidden="true" />}
    </button>
  );
}

export function UserChip({ name, onClick }: { name: string; onClick?: () => void }) {
  return (
    <button type="button" className={styles.user} onClick={onClick}>
      <span className={styles.av} aria-hidden="true">
        <Icon name="user" size={18} />
      </span>
      <span className={styles.userName}>{name}</span>
    </button>
  );
}
