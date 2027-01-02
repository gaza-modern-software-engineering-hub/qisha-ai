import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticImport } from '../fixtures/syntheticImport';
import { ImportWizard } from '../ImportWizard';
import type { PreviewState } from '../types';
import styles from './DataImportPreview.module.css';

const STATES: PreviewState[] = ['ready', 'loading', 'empty', 'clean', 'failure'];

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
  const { notify } = useShell();
  const [state, setState] = useState<PreviewState>('ready');
  return (
    <>
      <PageContent>
        <ImportWizard
          dataset={syntheticImport}
          previewState={state}
          onPreviewReset={() => setState('ready')}
          onNotify={notify}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no files are read · no authentication</span>
        <div role="group" aria-label="Simulated data state">
          {STATES.map((s) => (
            <button key={s} type="button" aria-pressed={state === s} onClick={() => setState(s)}>
              {s}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only route (/dev/data-import-preview). Not available in production builds. */
export default function DataImportPreview() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="import"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
