import { useTranslation } from 'react-i18next';
import { useLocale } from '../../i18n/useLocale';
import type { Locale } from '../../i18n/i18n';
import styles from './Shell.module.css';

/** Two-button language group; persistence and document direction are handled by the existing i18n foundation. */
export function LanguageToggle({ onSelect }: { onSelect: (locale: Locale) => void }) {
  const { t } = useTranslation();
  const { locale } = useLocale();
  return (
    <div className={styles.lang} role="group" aria-label={t('shell.language')}>
      <button
        type="button"
        lang="ar"
        aria-pressed={locale === 'ar'}
        onClick={() => locale !== 'ar' && onSelect('ar')}
      >
        العربية
      </button>
      <button
        type="button"
        lang="en"
        aria-pressed={locale === 'en'}
        onClick={() => locale !== 'en' && onSelect('en')}
      >
        EN
      </button>
    </div>
  );
}
