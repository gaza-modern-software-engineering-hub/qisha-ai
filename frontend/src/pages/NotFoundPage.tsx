import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { Page } from '../components/layout/Page';
import { EmptyState } from '../components/ui';
import { useDocumentTitle } from '../i18n/useDocumentTitle';

export default function NotFoundPage() {
  const { t } = useTranslation();
  useDocumentTitle(`${t('app.name')} — ${t('notFound.title')}`);
  return (
    <Page>
      <EmptyState
        title={t('notFound.title')}
        description={t('notFound.body')}
        action={<Link to="/">{t('notFound.home')}</Link>}
      />
    </Page>
  );
}
