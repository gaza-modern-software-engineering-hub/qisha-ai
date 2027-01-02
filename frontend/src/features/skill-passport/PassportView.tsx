import { useState } from 'react';
import { useNavigate } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset, AssessmentRecord } from '../assessments/types';
import { AmbiguityBanner, ParticipantBar, PassportHead } from './controls';
import { buildPassport, isRecorded } from './model';
import { spPaths } from './paths';
import { ctxText, SkillRows } from './parts';
import { an, tstyles, useNames } from './shared';
import {
  IsoDate,
  Ltr,
  MissingCell,
  NoteList,
  RecordBadge,
  RecordDialog,
  ResponsiveTable,
  recordKind,
  sp,
  useSp,
  type Column,
} from './ui';

export function PassportView({ data, participantRef }: { data: AssessmentDataset; participantRef: string }) {
  const t = useSp();
  const names = useNames(data);
  const navigate = useNavigate();
  const ev = buildPassport(data, participantRef);
  const [dialog, setDialog] = useState<{ record: AssessmentRecord; context: string } | null>(null);

  const rows = ev.enrolments
    .flatMap((e) => e.records.map((r) => ({ r, e })))
    .sort((a, b) => (a.r.date ?? '9999').localeCompare(b.r.date ?? '9999') || a.r.id.localeCompare(b.r.id));

  const columns: Column<(typeof rows)[number]>[] = [
    {
      id: 'ref',
      head: t('th_ref'),
      label: t('th_ref'),
      width: 'minmax(0,1.2fr)',
      cell: ({ r }) => <Ltr className={sp.id}>{r.id}</Ltr>,
    },
    {
      id: 'type',
      head: t('th_type'),
      label: t('th_type'),
      width: 'minmax(0,0.8fr)',
      cell: ({ r }) => t(r.type === 'pre' ? 'pre' : 'post'),
    },
    {
      id: 'ctx',
      head: t('th_ctx'),
      label: t('th_ctx'),
      width: 'minmax(0,1.6fr)',
      cell: ({ e }) => ctxText(names, e),
    },
    {
      id: 'date',
      head: t('th_date'),
      label: t('th_date'),
      width: 'minmax(0,0.9fr)',
      cell: ({ r }) => <IsoDate d={r.date} />,
    },
    {
      id: 'score',
      head: t('th_score'),
      label: t('th_score'),
      width: 'minmax(0,0.8fr)',
      cell: ({ r }) => (isRecorded(r) ? <span className={sp.num}>{r.score}</span> : <MissingCell />),
    },
    {
      id: 'st',
      head: t('th_st'),
      label: t('th_st'),
      width: 'minmax(0,1fr)',
      cell: ({ r }) => <RecordBadge kind={recordKind(r)} />,
    },
    {
      id: 'ac',
      head: <span className={sp.sr}>{t('th_ac')}</span>,
      label: t('th_ac'),
      width: 'minmax(150px,0.9fr)',
      cell: ({ r, e }) => (
        <button
          type="button"
          className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
          aria-label={`${t('b_rec')}: ${r.id}`}
          onClick={() => setDialog({ record: r, context: ctxText(names, e) })}
        >
          {t('b_rec')}
        </button>
      ),
    },
  ];

  const goEvidence = (context: string, skill: string) =>
    void navigate(
      `${spPaths.evidence(participantRef)}?prog=${encodeURIComponent(context)}&skill=${encodeURIComponent(skill)}`,
    );
  const incomplete = ev.slots.filter((s) => s.state !== 'pair');

  return (
    <div className={sp.wrap}>
      <ParticipantBar data={data} participantRef={participantRef} view="passport" />
      <PassportHead evidence={ev} names={names} />
      <AmbiguityBanner evidence={ev} />
      {ev.recorded.length === 0 ? (
        <section className={`${tstyles.card} ${sp.head}`} role="note">
          <div className={sp.none}>
            <TIcon name="dash2" />
            <div>
              <b>{t('mi_t')}</b>
              <p>{t('mi_s')}</p>
            </div>
          </div>
        </section>
      ) : null}

      <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-ok">
        <div className={an.ct}>
          <div>
            <h2 id="sp-h-ok">
              {t('ok_t')} <span className={sp.num}>{ev.pairCount}</span>
            </h2>
            <p>{t('ok_s')}</p>
          </div>
        </div>
        {ev.pairCount ? (
          <SkillRows enrolments={ev.enrolments} mode="pair" names={names} onEvidence={goEvidence} />
        ) : (
          <div className={sp.none}>
            <TIcon name="dash2" />
            <span>{t('ok_0')}</span>
          </div>
        )}
      </section>

      <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-no">
        <div className={an.ct}>
          <div>
            <h2 id="sp-h-no">
              {t('no_t')} <span className={sp.num}>{incomplete.length}</span>
            </h2>
            <p>{t('no_s')}</p>
          </div>
        </div>
        {incomplete.length ? (
          <SkillRows enrolments={ev.enrolments} mode="incomplete" names={names} onEvidence={goEvidence} />
        ) : (
          <div className={sp.none}>
            <TIcon name="check" />
            <span>{t('no_0')}</span>
          </div>
        )}
      </section>

      <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-rec">
        <div className={an.ct}>
          <div>
            <h2 id="sp-h-rec">{t('rec_t')}</h2>
            <p>{t('rec_s')}</p>
          </div>
        </div>
        <ResponsiveTable caption={t('rec_t')} columns={columns} rows={rows} rowKey={({ r }) => r.id} />
      </section>

      <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-nt">
        <div className={an.ct}>
          <div>
            <h2 id="sp-h-nt">{t('nt_t')}</h2>
          </div>
        </div>
        <NoteList />
      </section>

      {dialog ? (
        <RecordDialog
          record={dialog.record}
          data={data}
          contextLabel={dialog.context}
          onClose={() => setDialog(null)}
        />
      ) : null}
    </div>
  );
}
