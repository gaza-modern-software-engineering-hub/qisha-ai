import { forwardRef } from 'react';
import { useTranslation } from 'react-i18next';
import { LOGO_SIZES, Logo } from '../../components/brand/Logo';
import { LoginForm, type LoginFormProps } from './LoginForm';
import styles from './SignInPanel.module.css';

export const SignInPanel = forwardRef<HTMLElement, LoginFormProps>(function SignInPanel(props, ref) {
  const { t } = useTranslation();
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
        <h1 id="login-title" className={styles.title}>
          {t('login.title')}
        </h1>
        <p className={styles.subtitle}>{t('login.subtitle')}</p>
        <LoginForm {...props} />
        <p className={styles.note}>{t('login.note')}</p>
      </div>
    </section>
  );
});
