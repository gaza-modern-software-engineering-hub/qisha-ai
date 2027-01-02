import type { ReactNode } from 'react';
import styles from './Shell.module.css';

/** The page's main landmark and skip-link target. */
export function PageContent({ children }: { children: ReactNode }) {
  return (
    <main id="main" tabIndex={-1} className={styles.main}>
      {children}
    </main>
  );
}
