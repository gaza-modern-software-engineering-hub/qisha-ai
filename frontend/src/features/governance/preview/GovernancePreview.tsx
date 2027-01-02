import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useSearchParams } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticAdapter } from '../../assessments/adapter';
import styles from '../../training/preview/TrainingPreview.module.css';
import { GovernancePage } from '../GovernancePage';
import { GOV_SIMS, parseDrawer } from '../model';
import { viewFromPath } from '../paths';
import type { GovSim } from '../types';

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
  const [params] = useSearchParams();
  const { notify } = useShell();
  const [sim, setSim] = useState<GovSim>('ready');
  const view = viewFromPath(pathname);
  return (
    <>
      <PageContent>
        <GovernancePage
          data={syntheticAdapter.getDataset()}
          view={view}
          sim={sim}
          drawer={parseDrawer(params.get('dr'))}
          onRetry={() => setSim('ready')}
          notify={notify}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no authorization, audit logging, retention or export</span>
        <div role="group" aria-label="Simulated state">
          {GOV_SIMS.map((s) => (
            <button key={s} type="button" aria-pressed={sim === s} onClick={() => setSim(s)}>
              {s}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only previews (/dev/governance-preview/*). Not available in production builds. */
export default function GovernancePreview() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="governance"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
