import { useTranslation } from 'react-i18next';
import { Logo, LOGO_SIZES } from '../components/brand/Logo';
import { Page, Stack } from '../components/layout/Page';
import { Button, Card } from '../components/ui';
import { useDocumentTitle } from '../i18n/useDocumentTitle';
import { useLocale } from '../i18n/useLocale';

// Placeholder shell only. Product screens (Login, Dashboard, ...) await the Figma designs.
export default function FoundationPage() {
  const { t } = useTranslation();
  const { locale, setLocale } = useLocale();
  useDocumentTitle(t('app.title'));
  return (
    <Page>
      <Card>
        <Stack>
          <Logo width={LOGO_SIZES.foundation} alt={t('app.name')} />
          <h1>{t('app.title')}</h1>
          <p>{t('app.body')}</p>
          <Button
            variant="secondary"
            lang={locale === 'en' ? 'ar' : 'en'}
            onClick={() => setLocale(locale === 'en' ? 'ar' : 'en')}
          >
            {t('app.switchLanguage')}
          </Button>
        </Stack>
      </Card>
    </Page>
  );
}
