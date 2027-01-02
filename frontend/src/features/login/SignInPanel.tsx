import { forwardRef, useCallback, useState, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { LOGO_SIZES, Logo } from '../../components/brand/Logo';
import { useDocumentTitle } from '../../i18n/useDocumentTitle';
import { LoginForm, type LoginFormProps } from './LoginForm';
import type { PendingVerification } from './types';
import { UnconfirmedNotice } from './UnconfirmedNotice';
import { VerifyForm } from './VerifyForm';
import styles from './SignInPanel.module.css';

export interface SignInPanelProps extends Pick<LoginFormProps, 'authenticate' | 'onSuccess'> {
  headingRef?: Ref<HTMLHeadingElement>;
}

export const SignInPanel = forwardRef<HTMLElement, SignInPanelProps>(function SignInPanel(
  { authenticate, onSuccess, headingRef },
  ref,
) {
  const { t } = useTranslation();
  const [pending, setPending] = useState<PendingVerification | null>(null);
  const [restarted, setRestarted] = useState(false);
  // Counts unconfirmed sign-ins, so each one shows and announces a fresh warning. Zero means none.
  const [unconfirmed, setUnconfirmed] = useState(0);
  const onUnconfirmed = useCallback(() => setUnconfirmed((n) => n + 1), []);
  useDocumentTitle(`${t('app.name')} — ${pending ? t('login.codeTitle') : t('login.submit')}`);
  return (
    <section ref={ref} className={styles.panel} aria-labelledby="login-title">
      <div
        className={styles.plate}
        style={
          {
            '--logo-w': `${LOGO_SIZES.login}px`,
            '--logo-wc': `${LOGO_SIZES.loginCompact}px`,
          } as React.CSSProperties
        }
      >
        {/* Frost & Gold logo: transparent dark-background variant, no container or glow. */}
        <Logo variant="dark" width={LOGO_SIZES.login} alt={t('app.name')} />
      </div>
      <div className={styles.core}>
        <p className={styles.kicker}>{t('login.kicker')}</p>
        <h1 ref={headingRef} tabIndex={-1} id="login-title" className={styles.title}>
          {pending ? t('login.codeTitle') : t('login.title')}
        </h1>
        <p className={styles.subtitle}>{t('login.subtitle')}</p>
        {unconfirmed > 0 && <UnconfirmedNotice key={unconfirmed} onContinue={onSuccess} />}
        {pending ? (
          <VerifyForm
            pending={pending}
            onUnconfirmed={onUnconfirmed}
            onSuccess={onSuccess}
            onRestart={() => {
              setPending(null);
              setRestarted(true);
            }}
          />
        ) : (
          <LoginForm
            authenticate={authenticate}
            onUnconfirmed={onUnconfirmed}
            onSuccess={onSuccess}
            onPending={(next) => {
              setPending(next);
              // The pending sign-in replaced any session a check had found.
              setUnconfirmed((n) => (n > 0 ? n + 1 : 0));
            }}
            focusOnMount={restarted}
          />
        )}
        <p className={styles.note}>{t('login.note')}</p>
      </div>
    </section>
  );
});
