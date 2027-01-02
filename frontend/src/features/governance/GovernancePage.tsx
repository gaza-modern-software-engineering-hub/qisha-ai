import { useEffect, type ReactNode } from 'react';
import { GovProvider, useGov } from './context';
import { DrawerHost, DecideHost } from './overlays';
import { HERO } from './fixtures/vocab';
import { openReviewItems } from './model';
import { Hero, StateBox, type AssessmentDataset } from './shared';
import { AccessView } from './views/Access';
import { AuditView } from './views/Audit';
import { DataView } from './views/Data';
import { ModelView } from './views/Model';
import { OverviewView } from './views/Overview';
import { PolicyView } from './views/Policy';
import { PrivacyView } from './views/Privacy';
import { Banner, GIcon, GovTabs, g, tstyles } from './ui';
import type { Drawer, GovSim, GovView } from './types';

const SHORT: Record<GovView, string> = {
  overview: 'ov',
  data: 'da',
  privacy: 'pr',
  access: 'ac',
  model: 'md',
  audit: 'au',
  policy: 'po',
};

function Skeleton() {
  const { t } = useGov();
  return (
    <div className={`${tstyles.card} ${g.skel}`} role="status" aria-busy="true" aria-label={t('ld_a')}>
      {Array.from({ length: 6 }, (_, i) => (
        <i key={i} style={{ inlineSize: `${100 - (i % 3) * 12}%`, blockSize: i ? 36 : 22 }} />
      ))}
    </div>
  );
}

const VIEWS: Record<GovView, () => ReactNode> = {
  overview: () => <OverviewView />,
  data: () => <DataView />,
  privacy: () => <PrivacyView />,
  access: () => <AccessView />,
  model: () => <ModelView />,
  audit: () => <AuditView />,
  policy: () => <PolicyView />,
};

function Body({ onRetry }: { onRetry: () => void }) {
  const { t, view, sim, state } = useGov();
  if (sim === 'loading') return <Skeleton />;
  if (sim === 'error')
    return <StateBox kind="er" title={t('er_t')} body={t('er_s')} action="retry" onAction={onRetry} />;
  if (sim === 'empty') return <StateBox kind="nd" title={t('em_t')} body={t('em_s')} />;
  if (sim === 'unavailable') return <StateBox kind="nd" title={t('un_t')} body={`${t('un_s')} ${t('un')}`} />;
  const open = openReviewItems(state.dec).length;
  return (
    <>
      {sim === 'insufficient' ? (
        <Banner tone="warn" icon="info" title={t('b_ins_t')}>
          {t('b_ins_s')}
        </Banner>
      ) : null}
      {sim === 'partial' ? (
        <Banner tone="warn" icon="warn" title={t('b_par_t')}>
          {t('b_par_s')}
        </Banner>
      ) : null}
      {sim === 'restricted' ? (
        <Banner tone="lock" icon="lock" title={t('b_res_t')}>
          {t('b_res_s')}
        </Banner>
      ) : null}
      {sim === 'pending' && view !== 'policy' ? (
        <Banner tone="warn" icon="clock" title={t('b_pen_t', { n: open })}>
          {t('b_pen_s')}
        </Banner>
      ) : null}
      {VIEWS[view]()}
    </>
  );
}

function Frame({ onRetry }: { onRetry: () => void }) {
  const { t, view, lang } = useGov();
  const short = SHORT[view];
  const h = HERO[view];
  useEffect(() => {
    const previous = document.title;
    document.title = t('title');
    return () => {
      document.title = previous;
    };
  }, [t]);
  return (
    <div className={`${tstyles.root} ${g.root}`}>
      <Hero
        kick={t('kick')}
        title={
          <>
            {lang === 'ar' ? h[2] : h[0]} <em>{lang === 'ar' ? h[3] : h[1]}</em>
          </>
        }
        sub={t(`hs_${short}`)}
        side={
          <div className={tstyles.qPill} role="note">
            <GIcon name="info" />
            <span>
              <b>{t('pillB')}</b> {t('pillT')}
            </span>
          </div>
        }
      />
      <GovTabs current={view} />
      <Body onRetry={onRetry} />
      <DrawerHost />
      <DecideHost />
    </div>
  );
}

/**
 * Governance page (development preview only). Seven views over isolated synthetic fixtures.
 * Nothing here authenticates, authorizes, logs, retains, deletes, trains, exports or sends anything; every
 * simulated choice lives in memory and disappears on reload.
 */
export function GovernancePage({
  data,
  view,
  sim,
  drawer,
  onRetry,
  notify,
}: {
  data: AssessmentDataset;
  view: GovView;
  sim: GovSim;
  drawer: Drawer | 'invalid' | null;
  onRetry: () => void;
  notify?: (m: string) => void;
}) {
  return (
    <GovProvider data={data} view={view} sim={sim} drawer={drawer} notify={notify}>
      <Frame onRetry={onRetry} />
    </GovProvider>
  );
}
