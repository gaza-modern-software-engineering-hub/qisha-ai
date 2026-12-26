/**
 * Skill Passport view-model (Phase 10). Pure functions over the shared synthetic assessments dataset.
 * Every rule here is an ILLUSTRATIVE development rule, not a production evidence framework or API contract:
 * - Recorded assessment = status is `done` and the overall score is not null.
 * - Skill evidence needs a recorded assessment AND a non-null skill score. A missing value is never zero.
 * - Pre and post are matched by participant + program + cohort (never across programs or cohorts).
 * - More than one candidate for the same pre/post slot is reported as ambiguous; none is picked silently and no
 *   retake policy is invented.
 * - Differences are post minus pre, descriptive and non-causal.
 */
import type {
  AssessmentDataset,
  AssessmentRecord,
  AssessmentType,
  CohortKey,
  Enrolment,
  SkillKey,
} from '../assessments/types';

export type EvidenceStatus = 'available' | 'partial' | 'unavailable';
export type SlotState = 'pair' | 'pre' | 'post' | 'none';

/** The candidates found for one pre or post slot of one enrolment. */
export type SlotPick =
  | { kind: 'none' }
  | { kind: 'one'; record: AssessmentRecord }
  | { kind: 'ambiguous'; records: AssessmentRecord[] };

export interface SkillSlot {
  programId: string;
  cohort: CohortKey;
  skill: SkillKey;
  pre: number | null;
  post: number | null;
  state: SlotState;
  /** Post minus pre, only when both are recorded. Descriptive, never causal. */
  diff: number | null;
  /** True when this slot has no usable pre or post because several candidate records exist. */
  ambiguous: boolean;
}

export interface EnrolmentEvidence {
  enrolment: Enrolment;
  programId: string;
  cohort: CohortKey;
  pre: SlotPick;
  post: SlotPick;
  slots: SkillSlot[];
  /** Every distinct record in this participant/program/cohort context (any status), in input order. */
  records: AssessmentRecord[];
}

export interface Scope {
  programId?: string;
  cohort?: string;
  skill?: string;
}

export interface PassportEvidence {
  participantRef: string;
  /** False when the participant has no enrolment inside the scope. */
  inScope: boolean;
  enrolments: EnrolmentEvidence[];
  slots: SkillSlot[];
  pairCount: number;
  slotCount: number;
  /** Slots with no usable evidence because of ambiguous duplicate records. */
  ambiguousCount: number;
  skillsWithAnyScore: SkillKey[];
  recorded: AssessmentRecord[];
  latestRecordedDate: string | null;
  status: EvidenceStatus;
}

export interface DataIssue {
  kind: 'ambiguous-record' | 'duplicate-record-id' | 'duplicate-enrolment' | 'orphan-record';
  participantRef: string;
  programId?: string;
  cohort?: string;
  ids?: string[];
}

export const isRecorded = (a: AssessmentRecord | null | undefined): a is AssessmentRecord =>
  !!a && a.status === 'done' && a.score !== null;

/** The skill score of a record, or null. Never coerces a missing value to zero. */
export function skillScore(a: AssessmentRecord | null | undefined, k: SkillKey): number | null {
  if (!isRecorded(a)) return null;
  const s = a.skills.find((x) => x.key === k);
  return s && s.score !== null ? s.score : null;
}

const active = (v: string | undefined) => (v && v !== 'all' ? v : undefined);
const ctxKey = (ref: string, program: string, cohort: string) => `${ref}\u0000${program}\u0000${cohort}`;

/** Enrolments without exact duplicates (first one wins; duplicates are reported by `dataIssues`). */
function uniqueEnrolments(data: AssessmentDataset, ref?: string): Enrolment[] {
  const seen = new Set<string>();
  return data.enrolments.filter((e) => {
    if (ref !== undefined && e.participantRef !== ref) return false;
    const k = ctxKey(e.participantRef, e.programId, e.cohort);
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/** Records without repeated ids (first one wins). */
function uniqueRecords(data: AssessmentDataset): AssessmentRecord[] {
  const seen = new Set<string>();
  return data.records.filter((r) => {
    if (seen.has(r.id)) return false;
    seen.add(r.id);
    return true;
  });
}

/**
 * Development-preview rule (not a production retake policy): only recorded assessments compete for a slot.
 * Scheduled, awaiting and unscored records stay in `records` (history) but never fill or block a slot.
 * Several recorded candidates stay unresolved: no latest or highest attempt is picked.
 */
function pick(records: AssessmentRecord[], type: AssessmentType): SlotPick {
  const c = records.filter((r) => r.type === type && isRecorded(r));
  if (c.length === 0) return { kind: 'none' };
  if (c.length === 1) return { kind: 'one', record: c[0] };
  return { kind: 'ambiguous', records: c };
}
const pickRecord = (p: SlotPick) => (p.kind === 'one' ? p.record : null);

export function buildPassport(data: AssessmentDataset, ref: string, scope: Scope = {}): PassportEvidence {
  const prog = active(scope.programId);
  const coh = active(scope.cohort);
  const skill = active(scope.skill);
  const records = uniqueRecords(data);
  const enrolments: EnrolmentEvidence[] = [];

  for (const e of uniqueEnrolments(data, ref)) {
    if (prog && e.programId !== prog) continue;
    if (coh && e.cohort !== coh) continue;
    const kept = e.skills.filter((s) => !skill || s.k === skill);
    if (!kept.length) continue;
    const own = records.filter(
      (r) => r.participantRef === ref && r.programId === e.programId && r.cohort === e.cohort,
    );
    const pre = pick(own, 'pre');
    const post = pick(own, 'post');
    const a = pickRecord(pre);
    const b = pickRecord(post);
    const slots = kept.map((s): SkillSlot => {
      const p = skillScore(a, s.k);
      const q = skillScore(b, s.k);
      return {
        programId: e.programId,
        cohort: e.cohort,
        skill: s.k,
        pre: p,
        post: q,
        state: p !== null && q !== null ? 'pair' : p !== null ? 'pre' : q !== null ? 'post' : 'none',
        diff: p !== null && q !== null ? q - p : null,
        ambiguous: pre.kind === 'ambiguous' || post.kind === 'ambiguous',
      };
    });
    enrolments.push({
      enrolment: e,
      programId: e.programId,
      cohort: e.cohort,
      pre,
      post,
      slots,
      records: own,
    });
  }

  const slots = enrolments.flatMap((x) => x.slots);
  const pairCount = slots.filter((s) => s.state === 'pair').length;
  const anyCount = slots.filter((s) => s.state !== 'none').length;
  const skillsWithAnyScore: SkillKey[] = [];
  for (const s of slots)
    if (s.state !== 'none' && !skillsWithAnyScore.includes(s.skill)) skillsWithAnyScore.push(s.skill);

  // Recorded assessments inside the scope, each counted once. Under a skill filter only records that carry that skill.
  const recorded: AssessmentRecord[] = [];
  for (const x of enrolments) {
    for (const r of x.records) {
      if (!isRecorded(r) || recorded.includes(r)) continue;
      if (skill && skillScore(r, skill as SkillKey) === null) continue;
      recorded.push(r);
    }
  }
  const latest = recorded.reduce<string | null>((m, r) => (r.date && (!m || r.date > m) ? r.date : m), null);

  return {
    participantRef: ref,
    inScope: enrolments.length > 0,
    enrolments,
    slots,
    pairCount,
    slotCount: slots.length,
    ambiguousCount: slots.filter((s) => s.ambiguous).length,
    skillsWithAnyScore,
    recorded,
    latestRecordedDate: latest,
    // Illustrative development rule (needs product, governance and backend approval before production).
    status: anyCount === 0 ? 'unavailable' : pairCount === slots.length ? 'available' : 'partial',
  };
}

/** Sorted participant references that have at least one enrolment inside the scope. */
export function listParticipants(data: AssessmentDataset, scope: Scope = {}): string[] {
  const refs = [...new Set(uniqueEnrolments(data).map((e) => e.participantRef))].sort();
  return refs.filter((r) => buildPassport(data, r, scope).inScope);
}

export interface EvidenceSummary {
  participants: number;
  available: number;
  partial: number;
  unavailable: number;
  recordedAssessments: number;
}

export function summarise(data: AssessmentDataset, refs: string[], scope: Scope = {}): EvidenceSummary {
  const all = refs.map((r) => buildPassport(data, r, scope));
  const n = (s: EvidenceStatus) => all.filter((p) => p.status === s).length;
  return {
    participants: all.length,
    available: n('available'),
    partial: n('partial'),
    unavailable: n('unavailable'),
    recordedAssessments: all.reduce((t, p) => t + p.recorded.length, 0),
  };
}

/** Unresolved data conditions. The shared synthetic fixture must report none. */
export function dataIssues(data: AssessmentDataset): DataIssue[] {
  const issues: DataIssue[] = [];
  const ids = new Map<string, number>();
  for (const r of data.records) ids.set(r.id, (ids.get(r.id) ?? 0) + 1);
  for (const [id, n] of ids) {
    if (n > 1) {
      const r = data.records.find((x) => x.id === id)!;
      issues.push({ kind: 'duplicate-record-id', participantRef: r.participantRef, ids: [id] });
    }
  }
  const enr = new Map<string, number>();
  for (const e of data.enrolments) {
    const k = ctxKey(e.participantRef, e.programId, e.cohort);
    enr.set(k, (enr.get(k) ?? 0) + 1);
  }
  for (const e of uniqueEnrolments(data)) {
    if ((enr.get(ctxKey(e.participantRef, e.programId, e.cohort)) ?? 0) > 1) {
      issues.push({
        kind: 'duplicate-enrolment',
        participantRef: e.participantRef,
        programId: e.programId,
        cohort: e.cohort,
      });
    }
  }
  const recs = uniqueRecords(data);
  const known = new Set(uniqueEnrolments(data).map((e) => ctxKey(e.participantRef, e.programId, e.cohort)));
  const orphans = new Map<string, string[]>();
  for (const r of recs) {
    if (!known.has(ctxKey(r.participantRef, r.programId, r.cohort))) {
      const k = ctxKey(r.participantRef, r.programId, r.cohort);
      orphans.set(k, [...(orphans.get(k) ?? []), r.id]);
    }
  }
  for (const [k, list] of orphans) {
    const [participantRef, programId, cohort] = k.split('\u0000');
    issues.push({ kind: 'orphan-record', participantRef, programId, cohort, ids: list });
  }
  for (const e of uniqueEnrolments(data)) {
    const own = recs.filter(
      (r) => r.participantRef === e.participantRef && r.programId === e.programId && r.cohort === e.cohort,
    );
    for (const type of ['pre', 'post'] as const) {
      const c = own.filter((r) => r.type === type && isRecorded(r));
      if (c.length > 1) {
        issues.push({
          kind: 'ambiguous-record',
          participantRef: e.participantRef,
          programId: e.programId,
          cohort: e.cohort,
          ids: c.map((r) => r.id),
        });
      }
    }
  }
  return issues;
}
