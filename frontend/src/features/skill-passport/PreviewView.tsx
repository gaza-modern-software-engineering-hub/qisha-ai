import { TIcon } from '../../components/icons/TIcon';
import { Logo, LOGO_SIZES } from '../../components/brand/Logo';
import type { AssessmentDataset } from '../assessments/types';
import { ParticipantBar } from './controls';
import { buildPassport } from './model';
import { ctxText, sourceDates } from './parts';
import { tstyles, useNames } from './shared';
import {
  DateRange,
  EvidenceBadge,
  IsoDate,
  Ltr,
  MissingCell,
  ResponsiveTable,
  sp,
  useSp,
  type Column,
} from './ui';
import type { SkillSlot } from './model';

/** Always-light document layout (also in Dark Mode). Content is derived from the fixture; nothing is shared or exported. */
export function PreviewView({ data, participantRef }: { data: AssessmentDataset; participantRef: string }) {
  const t = useSp();
  const names = useNames(data);
  const ev = buildPassport(data, participantRef);
  const rows = ev.enrolments.flatMap((e) => e.slots.map((s) => ({ e, s })));
  const columns: Column<(typeof rows)[number]>[] = [
    { id: 'sk', head: t('th_sk'), label: t('th_sk'), cell: ({ s }) => names.skill(s.skill) },
    { id: 'ctx', head: t('th_ctx'), label: t('th_ctx'), cell: ({ e }) => ctxText(names, e) },
    {
      id: 'pre',
      head: t('pre_s'),
      label: t('pre_s'),
      cell: ({ s }) => (s.pre === null ? <MissingCell /> : <span className={sp.num}>{s.pre}</span>),
    },
    {
      id: 'post',
      head: t('post_s'),
      label: t('post_s'),
      cell: ({ s }) => (s.post === null ? <MissingCell /> : <span className={sp.num}>{s.post}</span>),
    },
    {
      id: 'chg',
      head: t('th_chg'),
      label: t('th_chg'),
      cell: ({ s }: { s: SkillSlot }) =>
        s.diff === null ? (
          <MissingCell />
        ) : (
          <span>
            <span className={sp.num}>{`${s.diff > 0 ? '+' : s.diff < 0 ? '−' : ''}${Math.abs(s.diff)}`}</span>{' '}
            {t('pts', { count: Math.abs(s.diff) })}
          </span>
        ),
    },
    {
      id: 'dates',
      head: t('th_dates'),
      label: t('th_dates'),
      cell: ({ e }) => <DateRange dates={sourceDates(e)} />,
    },
  ];
  const recorded = [...ev.recorded].sort(
    (a, b) => (a.date ?? '').localeCompare(b.date ?? '') || a.id.localeCompare(b.id),
  );

  return (
    <div className={sp.wrap}>
      <ParticipantBar data={data} participantRef={participantRef} view="preview" />
      <div className={sp.pvbar}>
        <span className={`${tstyles.chip} ${tstyles.gd}`}>
          <TIcon name="flask" />
          {t('pv_prop')}
        </span>
        {/* Disabled by design: PDF export, certificates, sharing and verification codes are not part of this phase. */}
        <button
          type="button"
          className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
          aria-disabled="true"
          aria-describedby="sp-pdf-d"
          onClick={(e) => e.preventDefault()}
        >
          <TIcon name="lock" />
          {t('pdf_b')}
        </button>
        <span id="sp-pdf-d" className={sp.pdfd}>
          {t('pdf_d')}
        </span>
      </div>

      <article className={sp.paper} aria-labelledby="sp-h-doc">
        <header className={sp.dh}>
          <Logo variant="light" width={LOGO_SIZES.sidebar} alt={t('kick')} />
          <div>
            <span className={sp.eb}>{t('doc_eb')}</span>
            <h2 id="sp-h-doc">{t('doc_t')}</h2>
          </div>
        </header>
        <dl className={sp.dm}>
          <div>
            <dt>{t('m_pt')}</dt>
            <dd className={sp.ref}>
              <Ltr>{participantRef}</Ltr>
            </dd>
          </div>
          <div>
            <dt>{t('m_la')}</dt>
            <dd>
              <IsoDate d={ev.latestRecordedDate} />
            </dd>
          </div>
          <div>
            <dt>{t('m_rc')}</dt>
            <dd className={sp.num}>{ev.recorded.length}</dd>
          </div>
          <div>
            <dt>{t('m_ev')}</dt>
            <dd>
              <EvidenceBadge status={ev.status} />
            </dd>
          </div>
        </dl>
        <section aria-labelledby="sp-h-dp">
          <h3 id="sp-h-dp">{t('doc_pg')}</h3>
          <ul className={sp.dpl}>
            {ev.enrolments.map((e) => (
              <li key={`${e.programId}-${e.cohort}`}>
                <b>{names.programById(e.programId)}</b> · {names.cohort(e.cohort)}
                <small className={sp.sub}>
                  {t('pf_ctx', { a: e.slots.filter((s) => s.state === 'pair').length, b: e.slots.length })}
                </small>
              </li>
            ))}
          </ul>
        </section>
        <section aria-labelledby="sp-h-ds">
          <h3 id="sp-h-ds">{t('doc_sk')}</h3>
          {rows.length ? (
            <ResponsiveTable
              doc
              caption={t('doc_sk')}
              columns={columns}
              rows={rows}
              rowKey={({ e, s }) => `${e.programId}-${e.cohort}-${s.skill}`}
            />
          ) : (
            <p>{t('mi_s')}</p>
          )}
        </section>
        <section aria-labelledby="sp-h-de">
          <h3 id="sp-h-de">{t('doc_ev')}</h3>
          {recorded.length ? (
            <ul className={sp.dev}>
              {recorded.map((a) => (
                <li key={a.id}>
                  <Ltr className={sp.id}>{a.id}</Ltr>
                  <span>{t(a.type === 'pre' ? 'pre' : 'post')}</span>
                  <IsoDate d={a.date} />
                  <span>
                    {t('th_score')} <span className={sp.num}>{a.score}</span>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p>{t('doc_ev0')}</p>
          )}
        </section>
        <section className={sp.lim} aria-labelledby="sp-h-dl">
          <h3 id="sp-h-dl">{t('doc_lim')}</h3>
          <ul>
            {[1, 2, 3, 4, 5, 6].map((i) => (
              <li key={i}>{t(`nt_${i}`)}</li>
            ))}
          </ul>
        </section>
        <footer className={sp.df}>
          <span>{t('doc_f')}</span>
          <span>{t('syn_n')}</span>
        </footer>
      </article>
    </div>
  );
}
