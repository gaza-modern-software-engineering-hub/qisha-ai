import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { FailureAlert, RetryNotice, SubmitButton } from './FormParts';
import { AlertIcon, LockIcon } from './icons';
import styles from './LoginForm.module.css';
import type { PendingVerification } from './types';
import { signOutQuietly, useAttempt } from './useAttempt';

/**
 * Removes spaces, hyphens and invisible formatting such as bidirectional marks, which pasted codes
 * can carry, and converts Arabic-Indic and Persian digits.
 */
const normalizeCode = (value: string) =>
  value
    .replace(/[\s\p{Pd}\p{Cf}\u2212]/gu, '')
    .replace(/[٠-٩۰-۹]/g, (digit) => String(digit.charCodeAt(0) & 0xf));

export interface VerifyFormProps {
  pending: PendingVerification;
  onSuccess?: () => void;
  onUnconfirmed: () => void;
  onRestart: () => void;
}

/** Second step for a pending sign-in: a code from an authenticator app. */
export function VerifyForm({ pending, onSuccess, onUnconfirmed, onRestart }: VerifyFormProps) {
  const { t } = useTranslation();
  const uid = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [invalid, setInvalid] = useState<false | 'format' | 'refused'>(false);
  // Attempts refused for format while the field already had focus, which moving focus cannot announce.
  const [unmoved, setUnmoved] = useState(0);
  const { status, failure, waiting, blocked, run, reset } = useAttempt(onUnconfirmed);
  const busy = status === 'submitting';

  useEffect(() => inputRef.current?.focus(), []);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (blocked()) return;
    const code = normalizeCode(inputRef.current?.value ?? '');
    const bad = !/^\d+$/.test(code);
    setInvalid(bad && 'format');
    if (bad) {
      reset();
      setUnmoved((n) => (inputRef.current === document.activeElement ? n + 1 : 0));
      inputRef.current?.focus();
      return;
    }
    void run(() => pending.verify(code), {
      done: () => onSuccess?.(),
      late: (session) => {
        if (session) signOutQuietly(session);
      },
      failed: (reason) => {
        if (!reason || reason.kind === 'credentials') setInvalid('refused');
        if (!inputRef.current) return;
        inputRef.current.value = '';
        inputRef.current.focus();
      },
    });
  }

  // The status region stays outside the busy form, so progress is not held back.
  return (
    <>
      <form className={styles.form} noValidate onSubmit={onSubmit} aria-busy={busy}>
        <div id={`${uid}-help`} className={styles.stepHelp}>
          <p>{t('login.mfaPending')}</p>
          <p>{t('login.codeHelp')}</p>
        </div>
        {status === 'failed' && (
          <FailureAlert id={`${uid}-alert`} failure={failure} refusedText={t('login.codeRefused')} />
        )}
        {status === 'retry_ready' && <RetryNotice />}
        <div className={styles.field}>
          <label htmlFor={`${uid}-code`}>{t('login.codeLabel')}</label>
          <div className={`${styles.control} ${invalid ? styles.bad : ''}`}>
            <LockIcon className={styles.icon} />
            <input
              ref={inputRef}
              id={`${uid}-code`}
              className={styles.input}
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              required
              aria-invalid={invalid !== false || undefined}
              aria-describedby={[
                invalid === 'format' && `${uid}-error`,
                invalid === 'refused' && `${uid}-alert`,
                `${uid}-help`,
              ]
                .filter(Boolean)
                .join(' ')}
              onInput={() => setInvalid(false)}
            />
          </div>
          {invalid === 'format' && (
            <div id={`${uid}-error`} className={styles.message}>
              <AlertIcon />
              <span>{t('login.codeRequired')}</span>
            </div>
          )}
        </div>
        <SubmitButton label={t('login.verify')} busy={busy} waiting={waiting} />
        <button
          type="button"
          className={styles.restart}
          aria-disabled={busy || waiting || undefined}
          onClick={() => {
            if (!blocked()) onRestart();
          }}
        >
          {t('login.restart')}
        </button>
      </form>
      <span className={styles.srOnly} role="status">
        {busy
          ? t('login.verifying')
          : status === 'retry_ready'
            ? t('login.retryReady')
            : invalid === 'format' && unmoved > 0
              ? t('login.codeRequired') + (unmoved % 2 ? '' : '\u00A0')
              : ''}
      </span>
    </>
  );
}
