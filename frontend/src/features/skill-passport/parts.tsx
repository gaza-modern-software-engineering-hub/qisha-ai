import { useState } from 'react';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentRecord } from '../assessments/types';
import {
  isRecorded,
  skillScore,
  type EnrolmentEvidence,
  type PassportEvidence,
  type Scope,
  type SkillSlot,
  type SlotPick,
} from './model';
import { tipAttr } from './shared';
import {
  DateRange,
  DifferenceChip,
  EvidenceBadge,
  IsoDate,
  Ltr,
  MissingCell,
  RecordBadge,
  ScoreChip,
  cssVars,
  recordKind,
  sp,
  useSp,
  type SpNames,
} from './ui';

const one = (p: SlotPick): AssessmentRecord | null => (p.kind === 'one' ? p.record : null);
const recordedDate = (p: SlotPick) => {
  const r = one(p);
  return r && isRecorded(r) ? r.date : null;
};
const recordedId = (p: SlotPick) => {
  const r = one(p);
  return r && isRecorded(r) ? r.id : null;
};
const pending = (e: EnrolmentEvidence, type: 'pre' | 'post', status: 'wait' | 'sched') =>
  e.records.find((r) => r.type === type && r.status === status) ?? null;
export const sourceIds = (e: EnrolmentEvidence) =>
  [recordedId(e.pre), recordedId(e.post)].filter((x): x is string => !!x);
export const sourceDates = (e: EnrolmentEvidence) =>
  [recordedDate(e.pre), recordedDate(e.post)].filter((x): x is string => !!x);

/** Filter value of one enrolment. A program alone is not enough: it can be taken in more than one cohort. */
export const ctxValue = (e: { programId: string; cohort: string }) => `${e.programId}|${e.cohort}`;

/** The scope of a URL filter value; anything that is not one of the participant's enrolments means all. */
export function ctxScope(all: PassportEvidence, value: string): { value: string; scope: Scope } {
  const e = all.enrolments.find((x) => ctxValue(x) === value);
  return e ? { value, scope: { programId: e.programId, cohort: e.cohort } } : { value: 'all', scope: {} };
}

export const ctxText = (names: SpNames, e: { programId: string; cohort: EnrolmentEvidence['cohort'] }) =>
  `${names.programById(e.programId)} · ${names.cohort(e.cohort)}`;

export function ContextLabel({ names, e }: { names: SpNames; e: EnrolmentEvidence }) {
  return (
    <>
      {names.programById(e.programId)} <span className={sp.co}>· {names.cohort(e.cohort)}</span>
    </>
  );
}

/** Why a slot is incomplete, stated plainly: never a guess, never a zero. */
function whyText(t: ReturnType<typeof useSp>, e: EnrolmentEvidence, s: SkillSlot): string {
  if (s.ambiguous) return t('why_amb');
  if (s.state === 'pre') return pending(e, 'post', 'wait') ? t('why_wait') : t('why_nopost');
  if (s.state === 'post') return t('why_nopre');
  const sched = pending(e, 'pre', 'sched');
  return sched ? t('why_sched', { d: sched.date ?? '—' }) : t('why_none');
}

/** Skill rows for one participant: `pair` lists complete pairs, `incomplete` lists everything else. */
export function SkillRows({
  enrolments,
  mode,
  names,
  onEvidence,
}: {
  enrolments: EnrolmentEvidence[];
  mode: 'pair' | 'incomplete';
  names: SpNames;
  onEvidence: (context: string, skill: string) => void;
}) {
  const t = useSp();
  const multi = enrolments.length > 1;
  const items: React.ReactNode[] = [];
  for (const e of enrolments) {
    const rows = e.slots.filter((s) => (mode === 'pair' ? s.state === 'pair' : s.state !== 'pair'));
    if (!rows.length) continue;
    if (multi) {
      items.push(
        <li key={`g-${e.programId}-${e.cohort}`} className={sp.gh} role="presentation">
          <TIcon name="layers" />
          <span>{ctxText(names, e)}</span>
        </li>,
      );
    }
    for (const s of rows) {
      const key = `${e.programId}-${e.cohort}-${s.skill}`;
      if (mode === 'pair') {
        items.push(
          <li key={key} className={sp.sr2}>
            <div className={sp.sn}>
              <b>{names.skill(s.skill)}</b>
              {multi ? null : <span>{ctxText(names, e)}</span>}
              <span>
                <DateRange dates={sourceDates(e)} />
              </span>
            </div>
            <div className={sp.sv}>
              <ScoreChip kind="pre" value={s.pre} />
              <ScoreChip kind="post" value={s.post} />
              <DifferenceChip diff={s.diff} />
            </div>
            <div>
              <button
                type="button"
                className={`${sp.ex}`}
                onClick={() => onEvidence(ctxValue(e), s.skill)}
                aria-label={`${t('b_ev')}: ${names.skill(s.skill)}`}
              >
                <TIcon name="layers" />
                {t('b_ev')}
              </button>
            </div>
          </li>,
        );
      } else {
        items.push(
          <li key={key} className={`${sp.sr2} ${sp.inc}`}>
            <div className={sp.sn}>
              <b>{names.skill(s.skill)}</b>
              {multi ? null : <span>{ctxText(names, e)}</span>}
              <span className={sp.why}>
                <TIcon name="info" />
                <span>{whyText(t, e, s)}</span>
              </span>
            </div>
            <div className={sp.sv}>
              <ScoreChip
                kind="pre"
                value={s.pre}
                note={s.state === 'none' && pending(e, 'pre', 'sched') ? t('rs_sched') : null}
              />
              <ScoreChip
                kind="post"
                value={s.post}
                note={s.post === null && pending(e, 'post', 'wait') ? t('rs_wait') : null}
              />
            </div>
            <div>
              <EvidenceBadge status={s.state === 'none' ? 'unavailable' : 'partial'} />
            </div>
          </li>,
        );
      }
    }
  }
  return items.length ? <ul className={sp.sl}>{items}</ul> : null;
}

/* ---------- horizontal pre/post comparison ---------- */
export function ComparisonRow({
  slot,
  enrolment,
  names,
}: {
  slot: SkillSlot;
  enrolment: EnrolmentEvidence;
  names: SpNames;
}) {
  const t = useSp();
  const refs = sourceIds(enrolment);
  const dates = sourceDates(enrolment);
  const miss = t('nrec');
  const aria =
    `${names.skill(slot.skill)}: ${t('pre_s')} ${slot.pre ?? miss}, ${t('post_s')} ${slot.post ?? miss}` +
    (slot.diff !== null
      ? `, ${t('al_d', { d: `${slot.diff > 0 ? '+' : slot.diff < 0 ? '−' : ''}${Math.abs(slot.diff)}` })}`
      : '');
  const tipRows: [string, string][] = [
    [t('pre_s'), slot.pre === null ? miss : String(slot.pre)],
    [t('post_s'), slot.post === null ? miss : String(slot.post)],
    [t('th_src'), refs.length ? refs.join(', ') : miss],
  ];
  const line = (kind: 'pre' | 'post', label: string, v: number | null) => (
    <div className={sp.ln}>
      <span className={sp.lb}>{label}</span>
      <div className={`${sp.tr} ${v === null ? sp.miss : ''}`}>
        {v === null ? <span>{miss}</span> : <i className={sp[kind]} style={cssVars({ '--w': `${v}%` })} />}
      </div>
      <b className={sp.num}>{v === null ? '—' : v}</b>
    </div>
  );
  return (
    <div
      className={sp.cmp}
      tabIndex={0}
      role="group"
      aria-label={aria}
      data-tt={tipAttr(names.skill(slot.skill), tipRows, t('nc'))}
    >
      <div className={sp.cmph}>
        <b>{names.skill(slot.skill)}</b>
        {slot.diff !== null ? (
          <DifferenceChip diff={slot.diff} />
        ) : (
          <EvidenceBadge status={slot.state === 'none' ? 'unavailable' : 'partial'} />
        )}
      </div>
      {line('pre', t('pre_s'), slot.pre)}
      {line('post', t('post_s'), slot.post)}
      <div className={sp.skm}>
        {t('n_asm', { n: refs.length })}
        {dates.length ? (
          <>
            {' · '}
            <DateRange dates={dates} />
          </>
        ) : null}
      </div>
    </div>
  );
}

export function ChartAxis() {
  return (
    <div className={sp.axisRow} aria-hidden="true">
      <span />
      <div className={sp.axis}>
        {[0, 25, 50, 75, 100].map((n) => (
          <span key={n} className={sp.num}>
            {n}
          </span>
        ))}
      </div>
      <span />
    </div>
  );
}

/* ---------- time lanes: a line joins only the pre and post of the SAME program and cohort ---------- */
interface Pt {
  skill: SkillSlot['skill'];
  kind: 'pre' | 'post';
  value: number;
  date: string;
  id: string;
  e: EnrolmentEvidence;
}

export function timePoints(enrolments: EnrolmentEvidence[]): Pt[] {
  const pts: Pt[] = [];
  for (const e of enrolments) {
    for (const s of e.slots) {
      for (const [kind, rec, v] of [
        ['pre', one(e.pre), s.pre],
        ['post', one(e.post), s.post],
      ] as const) {
        if (v !== null && rec && rec.date)
          pts.push({ skill: s.skill, kind, value: v, date: rec.date, id: rec.id, e });
      }
    }
  }
  return pts;
}

const monthKey = (d: string) => d.slice(0, 7);
const nextMonth = (m: string) => {
  const y = +m.slice(0, 4);
  const mo = +m.slice(5) + 1;
  return mo > 12 ? `${y + 1}-01` : `${y}-${String(mo).padStart(2, '0')}`;
};

export function TimeLanes({ points, names }: { points: Pt[]; names: SpNames }) {
  const t = useSp();
  const dates = points.map((p) => p.date).sort();
  const months: string[] = [];
  for (let m = monthKey(dates[0]); m <= monthKey(dates[dates.length - 1]); m = nextMonth(m)) months.push(m);
  const t0 = Date.parse(`${months[0]}-01`);
  const t1 = Date.parse(`${nextMonth(months[months.length - 1])}-01`);
  const pos = (d: string) => Math.max(1.5, Math.min(98.5, ((Date.parse(d) - t0) / (t1 - t0)) * 100));
  const skills = [...new Set(points.map((p) => p.skill))];
  return (
    <div className={sp.tlw} tabIndex={0} role="region" aria-label={t('tl_t')}>
      <p className={sp.sr}>{t('tl_scroll')}</p>
      <div className={sp.tlc} style={cssVars({ '--ms': months.length })}>
        <div className={sp.tlr} aria-hidden="true">
          <span className={sp.lb} />
          <div className={sp.tla}>
            {months.map((m, i) => (
              <span
                key={m}
                style={cssVars({ '--x': `${((Date.parse(`${m}-01`) - t0) / (t1 - t0)) * 100}%` })}
              >
                <Ltr>{m.slice(5)}</Ltr>
                {m.slice(5) === '01' || i === 0 ? <small>{m.slice(0, 4)}</small> : null}
              </span>
            ))}
          </div>
        </div>
        {skills.map((k) => {
          const pp = points.filter((p) => p.skill === k);
          const groups = [...new Set(pp.map((p) => `${p.e.programId}|${p.e.cohort}`))];
          const segs = groups.flatMap((g) => {
            const a = pp.find((p) => `${p.e.programId}|${p.e.cohort}` === g && p.kind === 'pre');
            const b = pp.find((p) => `${p.e.programId}|${p.e.cohort}` === g && p.kind === 'post');
            return a && b ? [{ g, from: pos(a.date), to: pos(b.date) }] : [];
          });
          const preOnly = groups.some(
            (g) =>
              pp.some((p) => `${p.e.programId}|${p.e.cohort}` === g && p.kind === 'pre') &&
              !pp.some((p) => `${p.e.programId}|${p.e.cohort}` === g && p.kind === 'post'),
          );
          return (
            <div key={k} className={sp.tlr}>
              <span className={sp.lb}>
                {names.skill(k)}
                {groups.length > 1 ? <small>{t('tl_br', { n: groups.length })}</small> : null}
                {preOnly ? <small>{t('tl_np')}</small> : null}
              </span>
              <div className={sp.tlt}>
                {segs.map((s) => (
                  <i
                    key={s.g}
                    className={sp.sg}
                    style={cssVars({
                      '--x': `${Math.min(s.from, s.to)}%`,
                      '--w': `${Math.abs(s.to - s.from)}%`,
                    })}
                  />
                ))}
                {pp.map((p) => (
                  <span
                    key={`${p.id}-${p.kind}`}
                    className={`${sp.dt} ${sp[p.kind]}`}
                    tabIndex={0}
                    role="img"
                    aria-label={`${names.skill(k)}: ${t(p.kind === 'pre' ? 'pre' : 'post')} ${p.value}, ${p.date}, ${ctxText(names, p.e)}`}
                    style={cssVars({ '--x': `${pos(p.date)}%` })}
                    data-tt={tipAttr(
                      names.skill(k),
                      [
                        [t(p.kind === 'pre' ? 'pre' : 'post'), String(p.value)],
                        [t('th_date'), p.date],
                        [t('th_ref'), p.id],
                        [t('th_ctx'), ctxText(names, p.e)],
                      ],
                      t('tl_nc'),
                    )}
                  >
                    <b className={sp.num}>{p.value}</b>
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ---------- evidence timeline ---------- */
export interface TimelineRow {
  record: AssessmentRecord;
  e: EnrolmentEvidence;
  skills: { key: AssessmentRecord['skills'][number]['key']; score: number | null }[];
}

export function EvidenceTimeline({
  rows,
  names,
  onOpen,
}: {
  rows: TimelineRow[];
  names: SpNames;
  onOpen: (r: AssessmentRecord, opener: HTMLElement) => void;
}) {
  const t = useSp();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  return (
    <ol className={sp.tl}>
      {rows.map(({ record: a, e, skills }) => {
        const kind = recordKind(a);
        const isOpen = !!open[a.id];
        const cls = kind === 'rec' ? '' : kind === 'wait' ? sp.wait : sp.sched;
        return (
          <li key={a.id} className={`${sp.ti} ${cls}`}>
            <div className={sp.td}>
              <IsoDate d={a.date} missing={t('undated')} />
              <span>
                {kind === 'sched'
                  ? t('rs_sched')
                  : kind === 'wait'
                    ? t('rs_wait')
                    : t(a.type === 'pre' ? 'pre' : 'post')}
              </span>
            </div>
            <div className={sp.tn} aria-hidden="true">
              <i />
            </div>
            <article className={sp.tc} aria-label={a.id}>
              <header>
                <span className={`${sp.ty} ${sp[a.type]}`}>
                  <i aria-hidden="true" />
                  {t(a.type === 'pre' ? 'pre' : 'post')}
                </span>
                <Ltr className={sp.id}>{a.id}</Ltr>
                <RecordBadge kind={kind} />
              </header>
              <p className={sp.cx}>
                <ContextLabel names={names} e={e} />
              </p>
              <div className={sp.scoreRow}>
                <span>{t('th_score')}</span>
                {isRecorded(a) ? <b className={sp.num}>{a.score}</b> : <MissingCell />}
              </div>
              <div className={sp.tca}>
                <button
                  type="button"
                  className={sp.ex}
                  aria-expanded={isOpen}
                  aria-controls={`sp-x-${a.id}`}
                  onClick={() => setOpen((o) => ({ ...o, [a.id]: !o[a.id] }))}
                >
                  <TIcon name={isOpen ? 'up' : 'down'} />
                  {t('ev_sr', { n: skills.length })}
                </button>
                <button
                  type="button"
                  className={sp.ex}
                  aria-label={`${t('b_rec')}: ${a.id}`}
                  onClick={(ev) => onOpen(a, ev.currentTarget)}
                >
                  <TIcon name="arrow" />
                  {t('b_rec')}
                </button>
              </div>
              <div className={sp.tx} id={`sp-x-${a.id}`} hidden={!isOpen}>
                <ul>
                  {skills.map((s) => {
                    const v = skillScore(a, s.key);
                    return (
                      <li key={s.key}>
                        <span>{names.skill(s.key)}</span>
                        <span className={sp.num}>{v !== null ? v : <MissingCell />}</span>
                        <RecordBadge kind={v !== null ? 'rec' : 'x'} />
                      </li>
                    );
                  })}
                </ul>
                <p className={sp.skm}>{t('ev_rel')}</p>
              </div>
            </article>
          </li>
        );
      })}
    </ol>
  );
}
