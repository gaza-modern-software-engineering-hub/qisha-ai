import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router';
import { Page, Stack } from '../components/layout/Page';
import { Alert, Button, LoadingState } from '../components/ui';
import { createSessionTransport } from '../features/login/sessionTransport';
import { useDocumentTitle } from '../i18n/useDocumentTitle';
import { useTransitionFocus } from './transitionFocus';

type Outcome = 'active' | 'absent' | 'unknown';

function Checking() {
  const { t } = useTranslation();
  useDocumentTitle(`${t('app.name')} — ${t('session.checking')}`);
  return (
    <Page>
      <LoadingState label={t('session.checking')} />
    </Page>
  );
}

/** Stays mounted while the check is repeated, so the retry button keeps focus. */
function Unknown({ checking }: { checking: boolean }) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const headingRef = useTransitionFocus();
  useDocumentTitle(`${t('app.name')} — ${t('session.unknownTitle')}`);
  return (
    <Page>
      <Stack>
        <h1 ref={headingRef} tabIndex={-1}>
          {t('session.unknownTitle')}
        </h1>
        {!checking && <Alert tone="error">{t('session.unknown')}</Alert>}
        <p role="status">{checking ? t('session.checking') : ''}</p>
        <Button
          aria-disabled={checking || undefined}
          onClick={() => {
            // Visiting the same page again repeats the check.
            if (!checking) void navigate(location, { replace: true, state: location.state });
          }}
        >
          {t('session.retry')}
        </Button>
      </Stack>
    </Page>
  );
}

/**
 * Renders child routes only after the server confirms an active session, on every visit.
 * This decides what to show; authorization of each request stays on the server.
 */
export default function RequireSession() {
  const location = useLocation();
  const visit = location.key;
  const [checked, setChecked] = useState<{ visit: string; outcome: Outcome } | null>(null);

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

  const checking = checked?.visit !== visit;
  if (checked?.outcome === 'unknown') return <Unknown checking={checking} />;
  if (checking) return <Checking />;
  if (checked.outcome === 'absent') {
    const from = location.pathname + location.search + location.hash;
    return <Navigate to="/login" replace state={{ from }} />;
  }
  return <Outlet />;
}
