import { useId, type ReactNode } from 'react';
import styles from './Shell.module.css';

/** A labelled group of navigation items. Groups use role="group" (not headings) to keep heading order clean. */
export function NavigationGroup({ label, children }: { label: string; children: ReactNode }) {
  const labelId = useId();
  return (
    <div className={styles.group} role="group" aria-labelledby={labelId}>
      <span className={styles.groupLabel} id={labelId}>
        {label}
      </span>
      {children}
    </div>
  );
}
