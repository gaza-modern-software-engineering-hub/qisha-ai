import i18next from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from '../locales/en.json';
import ar from '../locales/ar.json';

export const SUPPORTED_LOCALES = ['en', 'ar'] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];
export type Direction = 'ltr' | 'rtl';

export const DIRECTION: Record<Locale, Direction> = { en: 'ltr', ar: 'rtl' };

export const LOCALE_STORAGE_KEY = 'qisha.locale';

function isLocale(value: unknown): value is Locale {
  return SUPPORTED_LOCALES.includes(value as Locale);
}

export function readStoredLocale(): Locale | null {
  try {
    const value = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    return isLocale(value) ? value : null;
  } catch {
    return null; // storage unavailable (privacy mode, SSR)
  }
}

function storeLocale(locale: string) {
  try {
    if (isLocale(locale)) window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    /* persistence is best-effort */
  }
}

export function createI18n(lng: Locale = readStoredLocale() ?? 'en') {
  const instance = i18next.createInstance();
  void instance.use(initReactI18next).init({
    resources: { en: { translation: en }, ar: { translation: ar } },
    lng,
    fallbackLng: 'en',
    supportedLngs: SUPPORTED_LOCALES,
    interpolation: { escapeValue: false },
    react: { useSuspense: false },
  });
  instance.on('languageChanged', storeLocale);
  return instance;
}

export const i18n = createI18n();
