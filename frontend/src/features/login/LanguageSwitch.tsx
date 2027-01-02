import { useTranslation } from 'react-i18next';
import type { Locale } from '../../i18n/i18n';
import styles from './LanguageSwitch.module.css';

export function LanguageSwitch({ locale, onChange }: { locale: Locale; onChange: (l: Locale) => void }) {
  const { t } = useTranslation();
  const options: ReadonlyArray<{ value: Locale; label: string }> = [
    { value: 'ar', label: 'العربية' },
    { value: 'en', label: 'English' },
  ];
  return (
    <div className={styles.switch} role="group" aria-label={t('login.language')}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          lang={o.value}
          aria-pressed={locale === o.value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
