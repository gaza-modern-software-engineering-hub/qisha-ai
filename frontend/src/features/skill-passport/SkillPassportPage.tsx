import { useEffect } from 'react';
import { Link } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { EvidenceView } from './EvidenceView';
import { OverviewView } from './OverviewView';
import { PassportView } from './PassportView';
import { PreviewView } from './PreviewView';
import { ProfileView } from './ProfileView';
import { dataIssues, listParticipants } from './model';
import { rememberRef, spPaths, type SpView } from './paths';
import { Hero, StateBox, tstyles, useTooltip } from './shared';
import type { SpSim } from './types';
import { BackIcon, SpSkeleton, SpTabs, sp, useSp } from './ui';

const SHORT: Record<SpView, string> = {
  overview: 'ov',
  passport: 'ps',
  profile: 'pf',
  evidence: 'ev',
  preview: 'pv',
};

/**
 * Skill Passport page (development preview only). Hero with the section links, then the view for the current state.
 * Everything shown is derived from the synthetic fixture; nothing here is a backend contract.
 */
export function SkillPassportPage({
  data,
  view,
  participantRef,
  sim,
  onRetry,
}: {
  data: AssessmentDataset;
  view: SpView;
  participantRef?: string;
  sim: SpSim;
  onRetry: () => void;
}) {
  const t = useSp();
  const tooltip = useTooltip();
  const known = participantRef !== undefined && listParticipants(data).includes(participantRef);
  const short = SHORT[view];

  useEffect(() => {
    document.title = t('title_doc');
  }, [t]);
  useEffect(() => {
    if (known && participantRef) rememberRef(participantRef);
  }, [known, participantRef]);

  let body: React.ReactNode;
  if (sim === 'loading') body = <SpSkeleton />;
  else if (sim === 'empty') body = <StateBox kind="nd" title={t('st_e_t')} body={t('st_e_s')} />;
  else if (sim === 'error')
    body = <StateBox kind="er" title={t('st_f_t')} body={t('st_f_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'noresults')
    body = <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={onRetry} />;
  else if (view === 'overview') body = <OverviewView data={data} />;
  else if (!known || !participantRef) {
    body = (
      <div className={sp.wrap}>
        <StateBox kind="nd" title={t('inv_t')} body={t('inv_s', { ref: participantRef ?? '' })} />
        <div>
          <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={spPaths.overview()}>
            <BackIcon />
            {t('b_dir')}
          </Link>
        </div>
      </div>
    );
  } else if (view === 'passport') body = <PassportView data={data} participantRef={participantRef} />;
  else if (view === 'profile') body = <ProfileView data={data} participantRef={participantRef} />;
  else if (view === 'evidence') body = <EvidenceView data={data} participantRef={participantRef} />;
  else body = <PreviewView data={data} participantRef={participantRef} />;

  // Duplicated ids/enrolments and orphan records are dropped by the model; say so instead of hiding it.
  const unresolved = dataIssues(data).filter((i) => i.kind !== 'ambiguous-record').length;
  return (
    <div className={`${tstyles.root} ${sp.root}`} {...tooltip.bind}>
      <Hero
        kick={t('kick')}
        title={
          <>
            {t(`hv_${short}_a`)} <em>{t(`hv_${short}_b`)}</em>
          </>
        }
        sub={t(`hs_${short}`)}
        side={
          <div className={tstyles.qPill} role="note">
            <TIcon name="info" />
            <span>
              <b>{t('pillB')}</b> {t('pillT')}
            </span>
          </div>
        }
      />
      {/* Below the hero (not inside it) so the strip uses the full content width and no tab is clipped. */}
      <SpTabs current={view} participantRef={participantRef && known ? participantRef : undefined} />
      {unresolved > 0 && sim === 'ready' ? (
        <div className={`${sp.banner} ${sp.warn}`} role="note">
          <TIcon name="warn" />
          <span>{t('dq_b', { n: unresolved })}</span>
        </div>
      ) : null}
      {body}
      {tooltip.node}
    </div>
  );
}
