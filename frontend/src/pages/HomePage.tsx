import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { useTransitionFocus } from '../app/transitionFocus';
import { Page, Stack } from '../components/layout/Page';
import { Alert, Button } from '../components/ui';
import { createSessionTransport } from '../features/login/sessionTransport';
import { useDocumentTitle } from '../i18n/useDocumentTitle';

/** Signed-in landing page. No product area is connected to the server yet, and it says so. */
export default function HomePage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [status, setStatus] = useState<'idle' | 'busy' | 'failed'>('idle');

  const headingRef = useTransitionFocus();
  useDocumentTitle(`${t('app.name')} — ${t('session.title')}`);

  async function signOut() {
    if (status === 'busy') return;
    setStatus('busy');
    try {
      await createSessionTransport().signOut();
    } catch {
      setStatus('failed');
      return;
    }
    void navigate('/login', { replace: true });
  }

  return (
    <Page>
      <Stack>
        <h1 ref={headingRef} tabIndex={-1}>
          {t('session.title')}
        </h1>
        <p>{t('session.body')}</p>
        {status === 'failed' && <Alert tone="error">{t('session.signOutFailed')}</Alert>}
        <Button variant="secondary" aria-disabled={status === 'busy' || undefined} onClick={signOut}>
          {t('session.signOut')}
        </Button>
      </Stack>
    </Page>
  );
}
