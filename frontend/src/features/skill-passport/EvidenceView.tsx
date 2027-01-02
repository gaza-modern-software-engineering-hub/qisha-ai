import { useState } from 'react';
import { useSearchParams } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset, AssessmentRecord, SkillKey } from '../assessments/types';
import { AmbiguityBanner, ParticipantBar, Sel } from './controls';
import { buildPassport, isRecorded, skillScore } from './model';
import { ctxScope, ctxText, ctxValue, EvidenceTimeline, type TimelineRow } from './parts';
import { StateBox, an, tstyles, useNames } from './shared';
import {
  IsoDate,
  Ltr,
  MissingCell,
  RecordBadge,
  RecordDialog,
  ResponsiveTable,
  ViewToggle,
  recordKind,
  sp,
  useSp,
  type Column,
} from './ui';

export function EvidenceView({ data, participantRef }: { data: AssessmentDataset; participantRef: string }) {
  const t = useSp();
  const names = useNames(data);
  const [params, setParams] = useSearchParams();
  const skill = params.get('skill') ?? 'all';
  const type = params.get('type') ?? 'all';
  const order = params.get('order') === 'desc' ? 'desc' : 'asc';
  const [mode, setMode] = useState<'chart' | 'table'>('chart');
  const [dialog, setDialog] = useState<{ record: AssessmentRecord; context: string } | null>(null);

  const set = (k: string, v: string, def = 'all') => {
    const next = new URLSearchParams(params);
    if (v === def) next.delete(k);
    else next.set(k, v);
    setParams(next, { replace: true });
  };

  const all = buildPassport(data, participantRef);
  const filter = ctxScope(all, params.get('prog') ?? 'all');
  const scoped = buildPassport(data, participantRef, filter.scope);
  const skillOptions = [...new Set(all.slots.map((s) => s.skill))] as SkillKey[];

  // Records of the chosen program, filtered by type and by skill (a record with no matching skill is left out).
  const rows: TimelineRow[] = [];
  for (const e of scoped.enrolments) {
    for (const r of e.records) {
      if (type !== 'all' && r.type !== type) continue;
      const skills = r.skills.filter((s) => skill === 'all' || s.key === skill);
      if (!skills.length) continue;
      rows.push({ record: r, e, skills });
    }
  }
  // Undated records are always last; dated ones follow the chosen order.
  rows.sort((a, b) => {
    const x = a.record.date;
    const y = b.record.date;
    if (!x && !y) return a.record.id.localeCompare(b.record.id);
    if (!x) return 1;
    if (!y) return -1;
    return x === y ? a.record.id.localeCompare(b.record.id) : (x < y ? -1 : 1) * (order === 'asc' ? 1 : -1);
  });

  const every = all.enrolments.flatMap((e) => e.records);
  const nRec = every.filter((r) => isRecorded(r)).length;
  const nWait = every.filter((r) => r.status === 'wait').length;
  const nSched = every.filter((r) => r.status === 'sched').length;
  const nNoScore = every.filter((r) => r.status === 'done' && r.score === null).length;

  const open = (r: AssessmentRecord, e: TimelineRow['e']) =>
    setDialog({ record: r, context: ctxText(names, e) });

  const flat = rows.flatMap((row) => row.skills.map((s) => ({ row, s })));
  const columns: Column<(typeof flat)[number]>[] = [
    { id: 'sk', head: t('th_sk'), label: t('th_sk'), cell: ({ s }) => names.skill(s.key) },
    {
      id: 'prog',
      head: t('th_prog'),
      label: t('th_prog'),
      cell: ({ row }) => names.programById(row.e.programId),
    },
    { id: 'coh', head: t('th_coh'), label: t('th_coh'), cell: ({ row }) => names.cohort(row.e.cohort) },
    {
      id: 'ref',
      head: t('th_ref'),
      label: t('th_ref'),
      cell: ({ row }) => (
        <button
          type="button"
          className={`${sp.refLink} ${sp.id}`}
          aria-label={`${t('b_rec')} ${row.record.id}`}
          onClick={() => open(row.record, row.e)}
        >
          <Ltr>{row.record.id}</Ltr>
        </button>
      ),
    },
    {
      id: 'type',
      head: t('th_type'),
      label: t('th_type'),
      cell: ({ row }) => t(row.record.type === 'pre' ? 'pre' : 'post'),
    },
    {
      id: 'score',
      head: t('th_score'),
      label: t('th_score'),
      cell: ({ row, s }) => {
        const v = skillScore(row.record, s.key);
        return v !== null ? <span className={sp.num}>{v}</span> : <MissingCell />;
      },
    },
    {
      id: 'date',
      head: t('th_date'),
      label: t('th_date'),
      cell: ({ row }) => <IsoDate d={row.record.date} missing={t('undated')} />,
    },
    {
      id: 'st',
      head: t('th_st'),
      label: t('th_st'),
      cell: ({ row, s }) => (
        <RecordBadge
          kind={
            skillScore(row.record, s.key) !== null
              ? 'rec'
              : recordKind(row.record) === 'rec'
                ? 'x'
                : recordKind(row.record)
          }
        />
      ),
    },
  ];

  const extra = (
    <>
      <Sel
        id="sp-fep"
        label={t('f_prog')}
        value={filter.value}
        onChange={(v) => set('prog', v)}
        options={[
          ['all', t('a_prog')],
          ...all.enrolments.map((e): [string, string] => [ctxValue(e), ctxText(names, e)]),
        ]}
      />
      <Sel
        id="sp-fes"
        label={t('f_sk')}
        value={skill}
        onChange={(v) => set('skill', v)}
        options={[['all', t('a_sk')], ...skillOptions.map((k): [string, string] => [k, names.skill(k)])]}
      />
      <Sel
        id="sp-fet"
        label={t('f_ty')}
        value={type}
        onChange={(v) => set('type', v)}
        options={[
          ['all', t('a_ty')],
          ['pre', t('pre')],
          ['post', t('post')],
        ]}
      />
      <Sel
        id="sp-feo"
        label={t('f_or')}
        value={order}
        onChange={(v) => set('order', v, 'asc')}
        options={[
          ['asc', t('or_a')],
          ['desc', t('or_d')],
        ]}
      />
    </>
  );

  return (
    <div className={sp.wrap}>
      <ParticipantBar data={data} participantRef={participantRef} view="evidence" extra={extra} />
      <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-how">
        <div className={an.ct}>
          <div>
            <h2 id="sp-h-how">{t('hw_t')}</h2>
            <p>{t('hw_s')}</p>
          </div>
        </div>
        <ol className={sp.flow}>
          <li>
            <TIcon name="target" />
            <b>{t('hw_1')}</b>
            <small>{t('hw_1s')}</small>
          </li>
          <li>
            <TIcon name="assessments" />
            <b>{t('hw_2')}</b>
            <small>{t('hw_2s')}</small>
          </li>
          <li>
            <TIcon name="layers" />
            <b>{t('hw_3')}</b>
            <small>{t('hw_3s')}</small>
          </li>
        </ol>
        <p className={an.src} role="status">
          {t('ev_sum', { a: nRec, b: nWait, c: nSched, d: nNoScore })}
        </p>
      </section>
      <AmbiguityBanner evidence={all} />

      {rows.length === 0 ? (
        <StateBox kind="nd" title={t('st_nr2_t')} body={t('st_nr2_s')} />
      ) : (
        <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-evt">
          <div className={an.ct}>
            <div>
              <h2 id="sp-h-evt">{t('ev_t')}</h2>
              <p>{t('ev_s')}</p>
            </div>
            <ViewToggle value={mode} onChange={setMode} label={t('chart_v') + ' / ' + t('table_v')} />
          </div>
          {mode === 'table' ? (
            <ResponsiveTable
              caption={t('ev_t')}
              columns={columns}
              rows={flat}
              rowKey={({ row, s }) => `${row.record.id}-${s.key}`}
            />
          ) : (
            <EvidenceTimeline
              rows={rows}
              names={names}
              onOpen={(r) => {
                const row = rows.find((x) => x.record.id === r.id);
                if (row) open(r, row.e);
              }}
            />
          )}
        </section>
      )}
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
