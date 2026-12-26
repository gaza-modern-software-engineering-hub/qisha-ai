import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FailureAlert, RetryNotice, SubmitButton } from './FormParts';
import { AlertIcon, EyeIcon, EyeOffIcon, IdIcon, LockIcon } from './icons';
import styles from './LoginForm.module.css';
import type { Authenticator, PendingVerification } from './types';
import { useLoginForm } from './useLoginForm';

export interface LoginFormProps {
  authenticate: Authenticator;
  /** A session may have been opened without this page being able to verify it. */
  onUnconfirmed: () => void;
  onSuccess?: () => void;
  onPending?: (pending: PendingVerification) => void;
  /** Moves focus to the first field, for a return from the verification step. */
  focusOnMount?: boolean;
}

export function LoginForm({
  authenticate,
  onUnconfirmed,
  onSuccess,
  onPending,
  focusOnMount = false,
}: LoginFormProps) {
  const { t } = useTranslation();
  const uid = useId();
  const ids = {
    identifier: `${uid}-identifier`,
    identifierError: `${uid}-identifier-error`,
    password: `${uid}-password`,
    passwordError: `${uid}-password-error`,
  };
  const {
    identifierRef,
    passwordRef,
    invalid,
    announce,
    status,
    mfaPending,
    failure,
    waiting,
    onSubmit,
    clearInvalid,
  } = useLoginForm(authenticate, onUnconfirmed, onSuccess, onPending);
  useEffect(() => {
    if (focusOnMount) identifierRef.current?.focus();
  }, [focusOnMount, identifierRef]);
  const [revealed, setRevealed] = useState(false);
  const busy = status === 'submitting';
  const Eye = revealed ? EyeOffIcon : EyeIcon;
  const announced = announce.fields
    .filter((field) => invalid[field])
    .map((field) => t(`login.${field}Required`))
    .join(' ');

  // The status region stays outside the busy form, so progress is not held back.
  return (
    <>
      <form className={styles.form} noValidate onSubmit={onSubmit} aria-busy={busy}>
        {mfaPending && (
          <div className={styles.alert} role="status">
            {t('login.mfaPending')}
          </div>
        )}
        {status === 'failed' && <FailureAlert failure={failure} refusedText={t('login.failure')} />}
        {status === 'retry_ready' && <RetryNotice />}

        <p className={styles.legend} aria-hidden="true">
          {t('login.requiredNote')}
        </p>

        <div className={styles.field}>
          <label htmlFor={ids.identifier}>
            {t('login.identifierLabel')}
            <span className={styles.req} aria-hidden="true">
              {' *'}
            </span>
          </label>
          <div className={`${styles.control} ${invalid.identifier ? styles.bad : ''}`}>
            <IdIcon className={styles.icon} />
            <input
              ref={identifierRef}
              id={ids.identifier}
              className={styles.input}
              required
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              placeholder={t('login.identifierPlaceholder')}
              aria-invalid={invalid.identifier || undefined}
              aria-describedby={invalid.identifier ? ids.identifierError : undefined}
              onInput={() => clearInvalid('identifier')}
            />
          </div>
          {invalid.identifier && (
            <div id={ids.identifierError} className={styles.message}>
              <AlertIcon />
              <span>{t('login.identifierRequired')}</span>
            </div>
          )}
        </div>

        <div className={styles.field}>
          <label htmlFor={ids.password}>
            {t('login.passwordLabel')}
            <span className={styles.req} aria-hidden="true">
              {' *'}
            </span>
          </label>
          <div className={`${styles.control} ${invalid.password ? styles.bad : ''}`}>
            <LockIcon className={styles.icon} />
            <input
              ref={passwordRef}
              id={ids.password}
              className={styles.input}
              type={revealed ? 'text' : 'password'}
              required
              autoComplete="current-password"
              placeholder={t('login.passwordPlaceholder')}
              aria-invalid={invalid.password || undefined}
              aria-describedby={invalid.password ? ids.passwordError : undefined}
              onInput={() => clearInvalid('password')}
            />
            <button
              type="button"
              className={styles.eye}
              aria-controls={ids.password}
              aria-label={revealed ? t('login.hidePassword') : t('login.showPassword')}
              onClick={() => {
                setRevealed((v) => !v);
                passwordRef.current?.focus();
              }}
            >
              <Eye />
            </button>
          </div>
          {invalid.password && (
            <div id={ids.passwordError} className={styles.message}>
              <AlertIcon />
              <span>{t('login.passwordRequired')}</span>
            </div>
          )}
        </div>

        {/* Remember-me and help have no confirmed requirements yet: shown as in the design, inert. */}
        <div className={styles.row}>
          <label className={styles.remember}>
            <input type="checkbox" disabled />
            <span>{t('login.rememberMe')}</span>
          </label>
          <button type="button" className={styles.help} disabled>
            {t('login.help')}
          </button>
        </div>

        <SubmitButton label={t('login.submit')} busy={busy} waiting={waiting} />
      </form>
      <span className={styles.srOnly} role="status">
        {busy
          ? t('login.verifying')
          : status === 'retry_ready'
            ? t('login.retryReady')
            : announced
              ? announced + (announce.attempt % 2 ? '' : '\u00A0')
              : ''}
      </span>
    </>
  );
}
