import { forwardRef, useState, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { LOGO_SIZES, Logo } from '../../components/brand/Logo';
import { LoginForm, type LoginFormProps } from './LoginForm';
import type { PendingVerification } from './types';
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
          {t('login.title')}
        </h1>
        <p className={styles.subtitle}>{t('login.subtitle')}</p>
        {pending ? (
          <VerifyForm
            pending={pending}
            onSuccess={onSuccess}
            onRestart={() => {
              setPending(null);
              setRestarted(true);
            }}
          />
        ) : (
          <LoginForm
            authenticate={authenticate}
            onSuccess={onSuccess}
            onPending={setPending}
            focusOnMount={restarted}
          />
        )}
        <p className={styles.note}>{t('login.note')}</p>
      </div>
    </section>
  );
});
