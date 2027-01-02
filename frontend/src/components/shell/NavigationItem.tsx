import { useTranslation } from 'react-i18next';
import type { NavigationItemConfig } from './navigation';
import { Icon } from './icons';
import styles from './Shell.module.css';

export interface NavigationItemProps {
  item: NavigationItemConfig;
  current: boolean;
  onSelect: (item: NavigationItemConfig) => void;
  onRailTipShow: (el: HTMLElement, label: string, delay: number) => void;
  onRailTipHide: () => void;
  /** id of the rail tooltip element while it is shown for this item. */
  describedBy?: string;
}

/**
 * One navigation entry. Unavailable entries stay focusable and reachable (so Governance and the
 * rest can always be found) but are exposed with aria-disabled and an "unavailable" description.
 */
export function NavigationItem({
  item,
  current,
  onSelect,
  onRailTipShow,
  onRailTipHide,
  describedBy,
}: NavigationItemProps) {
  const { t } = useTranslation();
  const label = t(`shell.nav.${item.id}`);
  const unavailable = !item.available;
  const tipLabel = unavailable ? `${label} — ${t('shell.unavailable')}` : label;
  return (
    <button
      type="button"
      className={styles.item}
      data-id={item.id}
      data-unavailable={unavailable || undefined}
      aria-current={current ? 'page' : undefined}
      aria-disabled={unavailable || undefined}
      aria-describedby={describedBy}
      onClick={() => onSelect(item)}
      onPointerEnter={(e) => e.pointerType !== 'touch' && onRailTipShow(e.currentTarget, tipLabel, 140)}
      onPointerLeave={onRailTipHide}
      onFocus={(e) => onRailTipShow(e.currentTarget, tipLabel, 0)}
      onBlur={onRailTipHide}
    >
      <Icon name={item.icon} size={19} />
      <span className={styles.lbl}>{label}</span>
      {unavailable && (
        <>
          <span className={styles.soon} aria-hidden="true">
            {t('shell.unavailableBadge')}
          </span>
          <span className={styles.srOnly}>{`(${t('shell.unavailable')})`}</span>
        </>
      )}
    </button>
  );
}
