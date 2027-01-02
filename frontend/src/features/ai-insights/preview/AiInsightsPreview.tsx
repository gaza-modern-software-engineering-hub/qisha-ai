import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticAdapter } from '../../assessments/adapter';
import styles from '../../training/preview/TrainingPreview.module.css';
import { AiInsightsPage } from '../AiInsightsPage';
import { viewFromPath } from '../paths';
import type { AiSim } from '../types';

const SIMS: AiSim[] = [
  'ready',
  'loading',
  'empty',
  'error',
  'modelunavail',
  'insufficient',
  'awaitval',
  'explunavail',
  'noresults',
];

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
  const [sim, setSim] = useState<AiSim>('ready');
  return (
    <>
      <PageContent>
        <AiInsightsPage
          data={syntheticAdapter.getDataset()}
          view={viewFromPath(pathname)}
          sim={sim}
          onBack={() => setSim('ready')}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic illustrative data · no model · no real operations</span>
        <div role="group" aria-label="Simulated state">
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

/** Development-only previews (/dev/ai-insights-preview/*). Not available in production builds. */
export default function AiInsightsPreview() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="ai"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
