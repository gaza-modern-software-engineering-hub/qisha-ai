import type { ReactNode } from 'react';
import { useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import styles from '../DataImport.module.css';

export function Panel({
  titleKey,
  children,
  footer,
}: {
  /** Prefix of the `<k>_t` / `<k>_s` title/subtitle strings. */
  titleKey: 'u' | 'p' | 'm' | 'v' | 'r';
  children: ReactNode;
  footer: ReactNode;
}) {
  const t = useT();
  return (
    <section className={`${styles.card} ${styles.pn} ${styles.enter}`} aria-labelledby="import-pt">
      <div className={styles.pnH}>
        <div>
          <h2 id="import-pt" className={styles.pt} tabIndex={-1} data-panel-title>
            {t(`${titleKey}_t`)}
          </h2>
          <p className={styles.sub}>{t(`${titleKey}_s`)}</p>
        </div>
      </div>
      <div className={styles.pnB}>{children}</div>
      {footer}
    </section>
  );
}

export function Footer({ left, right, extra }: { left: ReactNode; right: ReactNode; extra?: ReactNode }) {
  return (
    <div className={styles.pnF}>
      {left}
      <span className={styles.sp} />
      {extra}
      {right}
    </div>
  );
}

export function BackButton({ onClick }: { onClick: () => void }) {
  const t = useT();
  return (
    <button type="button" className={`${styles.bt} ${styles.gh}`} onClick={onClick}>
      <ImportIcon name="arrow" className={styles.bk} />
      {t('back')}
    </button>
  );
}

/**
 * Primary "Continue". When blocked it stays focusable (`aria-disabled`), shows the reason next to it,
 * links it via aria-describedby, and announces the same reason when activated.
 */
export function NextButton({
  reasonKey,
  label,
  onActivate,
  onBlocked,
}: {
  reasonKey: string;
  label?: string;
  onActivate: () => void;
  onBlocked: (reason: string) => void;
}) {
  const t = useT();
  const blocked = Boolean(reasonKey);
  const reason = blocked ? t(reasonKey) : '';
  return (
    <>
      {blocked && (
        <span className={styles.why} id="import-why">
          <ImportIcon name="info" />
          {reason}
        </span>
      )}
      <button
        type="button"
        className={`${styles.bt} ${styles.pr}`}
        aria-disabled={blocked || undefined}
        aria-describedby={blocked ? 'import-why' : undefined}
        onClick={() => (blocked ? onBlocked(reason) : onActivate())}
      >
        {label ?? t('cont')}
        <ImportIcon name="arrow" className={styles.fw} />
      </button>
    </>
  );
}
