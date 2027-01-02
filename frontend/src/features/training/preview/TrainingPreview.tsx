import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useParams } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticTraining } from '../fixtures/syntheticTraining';
import { ParticipantView, ParticipantsView } from '../ParticipantViews';
import { ProgramView } from '../ProgramView';
import { ProgramsView } from '../ProgramsView';
import type { SimState } from '../types';
import styles from './TrainingPreview.module.css';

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
  const { programId, participantId } = useParams();
  const [sim, setSim] = useState<SimState>('ready');
  const isParticipants = pathname.includes('/participants');
  const props = { data: syntheticTraining, sim, onRetry: () => setSim('ready') };
  useEffect(() => {
    document.title = t('training.title');
  }, [t, i18n.language]);
  let view;
  if (isParticipants)
    view = participantId ? (
      <ParticipantView {...props} participantId={participantId} />
    ) : (
      <ParticipantsView {...props} />
    );
  else view = programId ? <ProgramView {...props} programId={programId} /> : <ProgramsView {...props} />;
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

/** Development-only previews (/dev/training-preview/*). Not available in production builds. */
export default function TrainingPreview() {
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
      currentId={pathname.includes('/participants') ? 'participants' : 'programs'}
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      {/* Keyed by route so each view starts fresh (filters, tab, simulated state) like a real navigation. */}
      <PreviewBody key={pathname} />
    </AppShell>
  );
}
