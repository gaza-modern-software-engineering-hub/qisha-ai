import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import styles from '../../training/preview/TrainingPreview.module.css';
import { AnalyticsPage } from '../AnalyticsPage';
import { syntheticAnalyticsSource } from '../dataSource';
import { viewFromPath } from '../paths';
import type { AnalyticsSim } from '../types';

const SIMS: AnalyticsSim[] = ['ready', 'loading', 'empty', 'failure', 'insufficient', 'noresults'];

function PreviewTopBarControls() {
  const { t } = useTranslation();
  const { notify } = useShell();
  const toast = () => notify(t('shell.previewToast'));
  return (
    <>
      <TopBarIconButton label={t('shell.notifications')} icon="bell" dot onClick={toast} />
      <UserChip name={t('shell.demoUser')} onClick={toast} />
    </>
  );
}

function PreviewBody() {
  const { pathname } = useLocation();
  const [sim, setSim] = useState<AnalyticsSim>('ready');
  return (
    <>
      <PageContent>
        <AnalyticsPage
          data={syntheticAnalyticsSource.getDataset()}
          view={viewFromPath(pathname)}
          sim={sim}
          onRetry={() => setSim('ready')}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no real operations · no authentication</span>
        <div role="group" aria-label="Simulated data state">
          {SIMS.map((s) => (
            <button key={s} type="button" aria-pressed={sim === s} onClick={() => setSim(s)}>
              {s}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only previews (/dev/analytics-preview/*). Not available in production builds. */
export default function AnalyticsPreview() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="analytics"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
