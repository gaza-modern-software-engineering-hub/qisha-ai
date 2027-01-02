import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useParams } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticAdapter } from '../adapter';
import { CompareView } from '../CompareView';
import { DetailsView } from '../DetailsView';
import { HistoryView } from '../HistoryView';
import { OverviewView } from '../OverviewView';
import { SkillsView } from '../SkillsView';
import type { SimState } from '../types';
import styles from '../../training/preview/TrainingPreview.module.css';

const SIMS: SimState[] = ['ready', 'loading', 'empty', 'failure'];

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
  const { t, i18n } = useTranslation();
  const { pathname } = useLocation();
  const { recordId, participantId, programId } = useParams();
  const [sim, setSim] = useState<SimState>('ready');
  const props = { data: syntheticAdapter.getDataset(), sim, onRetry: () => setSim('ready') };
  useEffect(() => {
    document.title = t('assessments.title');
  }, [t, i18n.language]);
  let view;
  if (pathname.includes('/records/') && recordId) view = <DetailsView {...props} recordId={recordId} />;
  else if (pathname.includes('/history/') && participantId)
    view = <HistoryView {...props} participantId={participantId} />;
  else if (pathname.includes('/compare/') && participantId && programId)
    view = <CompareView {...props} participantId={participantId} programId={programId} />;
  else if (pathname.endsWith('/skills')) view = <SkillsView {...props} />;
  else view = <OverviewView {...props} />;
  return (
    <>
      <PageContent>{view}</PageContent>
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

/** Development-only previews (/dev/assessments-preview/*). Not available in production builds. */
export default function AssessmentsPreview() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="assessments"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody key={pathname} />
    </AppShell>
  );
}
