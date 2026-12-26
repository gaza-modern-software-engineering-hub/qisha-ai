import type { ReactNode } from 'react';
import { Link, useNavigate } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { buildPassport, listParticipants, type PassportEvidence } from './model';
import { spPaths, type SpView, pathFor } from './paths';
import { an, tstyles, trainingPaths, assessmentPaths } from './shared';
import { BackIcon, EvidenceBadge, Ltr, sp, useSp, type SpNames } from './ui';
import { ctxText } from './parts';

/** Distinct programs: one program taken in two cohorts is still one program. */
const programCount = (p: PassportEvidence) => new Set(p.enrolments.map((e) => e.programId)).size;

export function Sel({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
}) {
  return (
    <div className={an.f}>
      <label className={an.lb} htmlFor={id}>
        {label}
      </label>
      <span className={tstyles.qSel}>
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}

/** Participant select (preview stand-in for navigation from the directory), optional extra filters, back to directory. */
export function ParticipantBar({
  data,
  participantRef,
  view,
  extra,
}: {
  data: AssessmentDataset;
  participantRef: string;
  view: SpView;
  extra?: ReactNode;
}) {
  const t = useSp();
  const navigate = useNavigate();
  const refs = listParticipants(data);
  const opts: [string, string][] = refs.map((r) => {
    const p = buildPassport(data, r);
    return [
      r,
      `${r} · ${t(programCount(p) === 1 ? 'n_prog1' : 'n_prog', { n: programCount(p) })} · ${t(`ev_${p.status}`)}`,
    ];
  });
  return (
    <section className={`${tstyles.card} ${an.fb}`} aria-label={t('pb_l')}>
      <div className={an.fr}>
        <Sel
          id="sp-participant"
          label={t('pb_p')}
          value={participantRef}
          onChange={(v) => void navigate(pathFor(view === 'overview' ? 'passport' : view, v))}
          options={opts}
        />
        {extra}
        <div className={an.push}>
          <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={spPaths.overview()}>
            <BackIcon />
            {t('b_dir')}
          </Link>
        </div>
      </div>
    </section>
  );
}

/** Reference, programs and cohorts, four counts, evidence status, section actions and links into existing modules. */
export function PassportHead({ evidence, names }: { evidence: PassportEvidence; names: SpNames }) {
  const t = useSp();
  const ref = evidence.participantRef;
  const recordsTotal = evidence.enrolments.reduce((s, e) => s + e.records.length, 0);
  return (
    <section className={`${tstyles.card} ${sp.head}`} aria-labelledby="sp-h-head">
      <div className={sp.head1}>
        <span className={sp.seal} aria-hidden="true">
          <TIcon name="passport" />
        </span>
        <div>
          <span className={sp.eb}>{t('ph_eb')}</span>
          <h2 id="sp-h-head" className={sp.ref}>
            <Ltr>{ref}</Ltr>
          </h2>
          <div className={sp.chips}>
            {evidence.enrolments.map((e) => (
              <span key={`${e.programId}-${e.cohort}`} className={sp.pc}>
                <TIcon name="layers" />
                {ctxText(names, e)}
              </span>
            ))}
          </div>
        </div>
        <div className={an.push}>
          <EvidenceBadge status={evidence.status} />
        </div>
      </div>
      <dl className={sp.meta}>
        <div>
          <dt>{t('m_rc')}</dt>
          <dd>
            <span className={sp.num}>{evidence.recorded.length}</span>
            <small>{t('m_rc_s', { n: recordsTotal })}</small>
          </dd>
        </div>
        <div>
          <dt>{t('m_sk')}</dt>
          <dd className={sp.num}>{evidence.skillsWithAnyScore.length}</dd>
        </div>
        <div>
          <dt>{t('m_la')}</dt>
          <dd>
            {evidence.latestRecordedDate ? (
              <Ltr>{evidence.latestRecordedDate}</Ltr>
            ) : (
              <span className={sp.na}>{t('nrec')}</span>
            )}
          </dd>
        </div>
        <div>
          <dt>{t('m_pg')}</dt>
          <dd className={sp.num}>{programCount(evidence)}</dd>
        </div>
      </dl>
      <div className={sp.acts}>
        <Link className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`} to={spPaths.profile(ref)}>
          <TIcon name="chart" />
          {t('b_prof')}
        </Link>
        <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={spPaths.evidence(ref)}>
          <TIcon name="layers" />
          {t('b_ev')}
        </Link>
        <Link className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} to={spPaths.preview(ref)}>
          <TIcon name="book" />
          {t('b_prev')}
        </Link>
      </div>
      <div className={sp.lks}>
        <span className={sp.lkl}>{t('lk_l')}</span>
        <Link className={sp.link} to={trainingPaths.participant(ref)}>
          <TIcon name="arrow" />
          {t('lk_pp')}
        </Link>
        <Link className={sp.link} to={assessmentPaths.history(ref)}>
          <TIcon name="arrow" />
          {t('lk_ah')}
        </Link>
      </div>
    </section>
  );
}

export function AmbiguityBanner({ evidence }: { evidence: PassportEvidence }) {
  const t = useSp();
  if (!evidence.ambiguousCount) return null;
  return (
    <div className={`${sp.banner} ${sp.warn}`} role="note">
      <TIcon name="warn" />
      <span>
        {t('amb_b')} <b>{t('unres_count', { n: evidence.ambiguousCount })}</b>
      </span>
    </div>
  );
}
