import type { ReactNode } from 'react';
import { useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import styles from '../DataImport.module.css';

export type StateKind = 'failure' | 'empty';

/** Failure (alert) and plain empty boxes. "No data", "no findings" and "no match" have their own distinct boxes. */
export function StateBox({
  kind,
  prefix,
  onRetry,
  onReplace,
}: {
  kind: StateKind;
  /** i18n prefix, e.g. `e2` → e2_t / e2_s. */
  prefix: string;
  onRetry: () => void;
  onReplace: () => void;
}) {
  const t = useT();
  const failure = kind === 'failure';
  return (
    <div className={styles.empty} role={failure ? 'alert' : 'status'}>
      <span className={`${styles.eic}${failure ? ` ${styles.er}` : ''}`}>
        <ImportIcon name={failure ? 'err' : 'empty'} />
      </span>
      <b>{t(`${prefix}_t`)}</b>
      <p>{t(`${prefix}_s`)}</p>
      <div className={styles.row}>
        {failure && (
          <button type="button" className={`${styles.bt} ${styles.pr} ${styles.sm}`} onClick={onRetry}>
            <ImportIcon name="retry" />
            {t('retry')}
          </button>
        )}
        <button type="button" className={`${styles.bt} ${styles.gh} ${styles.sm}`} onClick={onReplace}>
          {t('replace')}
        </button>
      </div>
    </div>
  );
}

export function SkeletonRows({ rows, height }: { rows: number; height: number }) {
  return (
    <div className={styles.skTbl} aria-busy="true">
      {Array.from({ length: rows }, (_, i) => (
        <div
          key={i}
          className={styles.sk}
          style={{ blockSize: height, inlineSize: `${100 - (i % 3) * 9}%` }}
        />
      ))}
    </div>
  );
}

export function NoteBox({
  tone,
  icon,
  children,
}: {
  tone?: 'bl' | 'er';
  icon: 'info' | 'err';
  children: ReactNode;
}) {
  return (
    <div
      className={`${styles.note}${tone ? ` ${styles[tone]}` : ''}`}
      role={tone === 'er' ? 'alert' : undefined}
    >
      <ImportIcon name={icon} />
      <div>{children}</div>
    </div>
  );
}
