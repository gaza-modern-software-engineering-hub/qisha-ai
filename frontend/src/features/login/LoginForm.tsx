import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLang, type Lang } from '../../i18n/useLang';
import { AlertIcon, ArrowIcon, EyeIcon, EyeOffIcon, IdIcon, LockIcon } from './icons';
import styles from './LoginForm.module.css';
import type { SessionFailure } from './sessionTransport';
import type { Authenticator } from './types';
import { useLoginForm } from './useLoginForm';

const FAILURE_TEXT: Record<SessionFailure, string> = {
  credentials: 'login.failure',
  rate_limited: 'login.rateLimited',
  unavailable: 'login.unavailable',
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

export interface LoginFormProps {
  authenticate: Authenticator;
  onSuccess?: () => void;
}

export function LoginForm({ authenticate, onSuccess }: LoginFormProps) {
  const { t } = useTranslation();
  const lang = useLang();
  const uid = useId();
  const ids = {
    identifier: `${uid}-identifier`,
    identifierError: `${uid}-identifier-error`,
    password: `${uid}-password`,
    passwordError: `${uid}-password-error`,
  };
  const { identifierRef, passwordRef, invalid, announce, status, failure, waiting, onSubmit, clearInvalid } =
    useLoginForm(authenticate, onSuccess);
  const [revealed, setRevealed] = useState(false);
  const busy = status === 'submitting';
  const Eye = revealed ? EyeOffIcon : EyeIcon;

  return (
    <form className={styles.form} noValidate onSubmit={onSubmit} aria-busy={busy}>
      {status === 'mfa_pending' && (
        <div className={styles.alert} role="status">
          <div>
            <p>{t('login.mfaPending')}</p>
            <p>{t('login.mfaUnsupported')}</p>
          </div>
        </div>
      )}
      {status === 'retry_ready' && (
        <div className={styles.alert} role="status">
          {t('login.retryReady')}
        </div>
      )}
      {status === 'failed' && (
        <div className={styles.alert} role="alert">
          <AlertIcon />
          <span>
            {t(FAILURE_TEXT[failure?.kind ?? 'credentials'])}
            {failure?.retryAfterSeconds
              ? ` ${t('login.retryWait', { wait: formatWait(failure.retryAfterSeconds, lang) })}`
              : null}
          </span>
        </div>
      )}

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

      <button type="submit" className={styles.submit} aria-disabled={busy || waiting || undefined}>
        <span>{busy ? t('login.verifying') : t('login.submit')}</span>
        <span className={styles.chip} aria-hidden="true">
          {busy ? <span className={styles.spinner} /> : <ArrowIcon className={styles.arrow} />}
        </span>
      </button>
      <span className={styles.srOnly} role="status">
        {busy
          ? t('login.verifying')
          : announce.field
            ? t('login.passwordRequired') + (announce.attempt % 2 ? '' : '\u00A0')
            : ''}
      </span>
    </form>
  );
}
