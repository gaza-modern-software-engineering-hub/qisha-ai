import { useCallback, useEffect, useRef, useState, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { AppearanceMenu } from '../../appearance/AppearanceMenu';
import type { Locale } from '../../i18n/i18n';
import { useDocumentTitle } from '../../i18n/useDocumentTitle';
import { useLocale } from '../../i18n/useLocale';
import { AnalyticsDeck } from './AnalyticsDeck';
import { canonicalAuthenticator } from './authenticator';
import { LanguageSwitch } from './LanguageSwitch';
import styles from './LoginPage.module.css';
import { SignInPanel } from './SignInPanel';
import type { Authenticator } from './types';
import { usePointerEffects } from './usePointerEffects';
import { useReducedMotion } from './useReducedMotion';

const FADE_MS = 190;

export interface LoginPageProps {
  /** Injection seam for tests and the dev-only preview. The product route uses the default. */
  authenticate?: Authenticator;
  onSuccess?: () => void;
  headingRef?: Ref<HTMLHeadingElement>;
}

export default function LoginPage({
  authenticate = canonicalAuthenticator,
  onSuccess,
  headingRef,
}: LoginPageProps) {
  const { t } = useTranslation();
  const { locale, setLocale } = useLocale();
  const reducedMotion = useReducedMotion();
  const rootRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const timer = useRef<number>(0);
  const [fading, setFading] = useState(false);

  usePointerEffects(rootRef, panelRef, !reducedMotion);

  useDocumentTitle(`${t('app.name')} — ${t('login.submit')}`);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const changeLocale = useCallback(
    (next: Locale) => {
      if (next === locale || fading) return;
      if (reducedMotion) {
        setLocale(next);
        return;
      }
      setFading(true);
      timer.current = window.setTimeout(() => {
        setLocale(next);
        setFading(false);
      }, FADE_MS);
    },
    [locale, fading, reducedMotion, setLocale],
  );

  return (
    <div ref={rootRef} className={styles.root}>
      <div className={styles.bg} aria-hidden="true" />
      <div className={styles.controls}>
        <AppearanceMenu variant="onDark" />
        <LanguageSwitch locale={locale} onChange={changeLocale} />
      </div>
      <main className={`${styles.stage} ${fading ? styles.fading : ''}`}>
        <SignInPanel
          ref={panelRef}
          authenticate={authenticate}
          onSuccess={onSuccess}
          headingRef={headingRef}
        />
        <section className={styles.hero} aria-label={t('login.hero.kicker')}>
          <p className={styles.heroKicker}>{t('login.hero.kicker')}</p>
          <h2 className={styles.heroTitle}>
            {t('login.hero.pre')}
            <em>{t('login.hero.em')}</em>
            {t('login.hero.post')}
          </h2>
          <AnalyticsDeck />
        </section>
      </main>
    </div>
  );
}
