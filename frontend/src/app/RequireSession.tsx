import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, Outlet, useLocation } from 'react-router';
import { Page, Stack } from '../components/layout/Page';
import { Alert, Button, LoadingState } from '../components/ui';
import { createSessionTransport } from '../features/login/sessionTransport';

type Outcome = 'active' | 'absent' | 'unknown';

/**
 * Renders child routes only after the server confirms an active session, on every visit.
 * This decides what to show; authorization of each request stays on the server.
 */
export default function RequireSession() {
  const { t } = useTranslation();
  const location = useLocation();
  const [attempt, setAttempt] = useState(0);
  const [checked, setChecked] = useState<{ visit: string; outcome: Outcome } | null>(null);
  const visit = `${location.key}:${attempt}`;

  useEffect(() => {
    let latest = true;
    const settle = (outcome: Outcome) => {
      if (latest) setChecked({ visit, outcome });
    };
    createSessionTransport()
      .hasCurrentSession()
      .then(
        (active) => settle(active ? 'active' : 'absent'),
        () => settle('unknown'),
      );
    return () => {
      latest = false;
    };
  }, [visit]);

  if (checked?.visit !== visit) {
    return (
      <Page>
        <LoadingState label={t('session.checking')} />
      </Page>
    );
  }
  if (checked.outcome === 'absent') {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  if (checked.outcome === 'unknown') {
    return (
      <Page>
        <Stack>
          <Alert tone="error">{t('session.unknown')}</Alert>
          <Button onClick={() => setAttempt((n) => n + 1)}>{t('session.retry')}</Button>
        </Stack>
      </Page>
    );
  }
  return <Outlet />;
}
