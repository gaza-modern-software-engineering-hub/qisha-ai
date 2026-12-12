import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { DIRECTION, type Direction, type Locale } from './i18n';

export function useLocale(): { locale: Locale; dir: Direction; setLocale: (l: Locale) => void } {
  const { i18n } = useTranslation();
  const locale: Locale = i18n.resolvedLanguage === 'ar' ? 'ar' : 'en';
  return { locale, dir: DIRECTION[locale], setLocale: (l) => void i18n.changeLanguage(l) };
}

/** Keeps <html lang> and <html dir> in step with the active locale. */
export function useDocumentLocale(): void {
  const { locale, dir } = useLocale();
  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = dir;
  }, [locale, dir]);
}
