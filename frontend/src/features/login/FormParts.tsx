import { useTranslation } from 'react-i18next';
import { useLang, type Lang } from '../../i18n/useLang';
import { AlertIcon, ArrowIcon } from './icons';
import styles from './LoginForm.module.css';
import type { SessionFailure, SessionTransportError } from './sessionTransport';

const FAILURE_TEXT: Record<Exclude<SessionFailure, 'credentials'>, string> = {
  rate_limited: 'login.rateLimited',
  unavailable: 'login.unavailable',
  unconfirmed: 'login.unconfirmed',
  unauthenticated: 'login.incomplete',
  unexpected: 'login.incomplete',
};

/** A server delay in seconds, or in minutes rounded up when it is longer than 90 seconds. */
function formatWait(seconds: number, lang: Lang): string {
  const minutes = seconds > 90;
  return new Intl.NumberFormat(lang === 'ar' ? 'ar-u-nu-latn' : 'en', {
    style: 'unit',
    unit: minutes ? 'minute' : 'second',
    unitDisplay: 'long',
  }).format(minutes ? Math.ceil(seconds / 60) : seconds);
}

export function FailureAlert({
  id,
  failure,
  refusedText,
}: {
  id?: string;
  failure: SessionTransportError | null;
  /** Shown when the submitted details were refused, or the cause is unknown. */
  refusedText: string;
}) {
  const { t } = useTranslation();
  const lang = useLang();
  return (
    <div id={id} className={styles.alert} role="alert">
      <AlertIcon />
      <span>
        {failure && failure.kind !== 'credentials' ? t(FAILURE_TEXT[failure.kind]) : refusedText}
        {failure?.retryAfterSeconds
          ? ` ${t('login.retryWait', { wait: formatWait(failure.retryAfterSeconds, lang) })}`
          : null}
      </span>
    </div>
  );
}

/** Visible copy only; the form's persistent status region announces the same text. */
export function RetryNotice() {
  const { t } = useTranslation();
  return (
    <div className={styles.alert} aria-hidden="true">
      {t('login.retryReady')}
    </div>
  );
}

export function SubmitButton({ label, busy, waiting }: { label: string; busy: boolean; waiting: boolean }) {
  const { t } = useTranslation();
  return (
    <button type="submit" className={styles.submit} aria-disabled={busy || waiting || undefined}>
      <span>{busy ? t('login.verifying') : label}</span>
      <span className={styles.chip} aria-hidden="true">
        {busy ? <span className={styles.spinner} /> : <ArrowIcon className={styles.arrow} />}
      </span>
    </button>
  );
}
