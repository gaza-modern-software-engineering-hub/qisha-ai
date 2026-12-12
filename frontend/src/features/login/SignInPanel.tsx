import { forwardRef } from 'react';
import { useTranslation } from 'react-i18next';
import logoUrl from '../../assets/brand/qisha-logo.png';
import { LoginForm, type LoginFormProps } from './LoginForm';
import styles from './SignInPanel.module.css';

export const SignInPanel = forwardRef<HTMLElement, LoginFormProps>(function SignInPanel(props, ref) {
  const { t } = useTranslation();
  return (
    <section ref={ref} className={styles.panel} aria-labelledby="login-title">
      <div className={styles.plate}>
        {/* Official logo: unmodified, always on a white plate (it has an opaque white background). */}
        <img src={logoUrl} width={176} height={68} alt={t('app.name')} />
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
