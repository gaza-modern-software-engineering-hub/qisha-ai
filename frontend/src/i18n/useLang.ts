import { useTranslation } from 'react-i18next';

export type Lang = 'ar' | 'en';

/** The active UI language, narrowed to the two supported ones. */
export function useLang(): Lang {
  const { i18n } = useTranslation();
  return i18n.language.startsWith('ar') ? 'ar' : 'en';
}
