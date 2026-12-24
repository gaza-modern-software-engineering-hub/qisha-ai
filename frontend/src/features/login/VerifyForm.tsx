import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { FailureAlert, RetryNotice, SubmitButton } from './FormParts';
import { AlertIcon, LockIcon } from './icons';
import styles from './LoginForm.module.css';
import type { PendingVerification } from './types';
import { useAttempt } from './useAttempt';

/** Removes spaces and converts Arabic-Indic and Persian digits, which some keyboards produce. */
const normalizeCode = (value: string) =>
  value.replace(/\s/g, '').replace(/[٠-٩۰-۹]/g, (digit) => String(digit.charCodeAt(0) & 0xf));

export interface VerifyFormProps {
  pending: PendingVerification;
  onSuccess?: () => void;
  onRestart: () => void;
}

/** Second step for a pending sign-in: a code from an authenticator app. */
export function VerifyForm({ pending, onSuccess, onRestart }: VerifyFormProps) {
  const { t } = useTranslation();
  const uid = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [invalid, setInvalid] = useState(false);
  const { status, failure, waiting, blocked, run, reset } = useAttempt();
  const busy = status === 'submitting';

  useEffect(() => inputRef.current?.focus(), []);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (blocked()) return;
    const code = normalizeCode(inputRef.current?.value ?? '');
    const bad = !/^\d+$/.test(code);
    setInvalid(bad);
    if (bad) {
      reset();
      inputRef.current?.focus();
      return;
    }
    void run(
      () => pending.verify(code),
      () => onSuccess?.(),
      () => {
        if (!inputRef.current) return;
        inputRef.current.value = '';
        inputRef.current.focus();
      },
    );
  }

  return (
    <form className={styles.form} noValidate onSubmit={onSubmit} aria-busy={busy}>
      <div id={`${uid}-help`} className={styles.stepHelp}>
        <p>{t('login.mfaPending')}</p>
        <p>{t('login.codeHelp')}</p>
      </div>
      {status === 'failed' && <FailureAlert failure={failure} refusedText={t('login.codeRefused')} />}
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
            aria-invalid={invalid || undefined}
            aria-describedby={`${invalid ? `${uid}-error ` : ''}${uid}-help`}
            onInput={() => setInvalid(false)}
          />
        </div>
        {invalid && (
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
      <span className={styles.srOnly} role="status">
        {busy ? t('login.verifying') : status === 'retry_ready' ? t('login.retryReady') : ''}
      </span>
    </form>
  );
}
