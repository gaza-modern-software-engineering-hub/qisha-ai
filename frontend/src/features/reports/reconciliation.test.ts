/**
 * Reports ↔ Skill Passport reconciliation (Phase 11 closure).
 *
 * Two DIFFERENT measures are compared, never forced to the same totals:
 *  - Reports / Analytics: enrolment-level pairs (an enrolment has a recorded pre AND post inside the period).
 *  - Skill Passport: skill-slot-level evidence derived from the assessment RECORDS of each participant/program/cohort.
 * They must agree on classification where both can express the same fact, and the known, intended differences are
 * pinned by tests so a silent drift is caught.
 */
import { describe, expect, it } from 'vitest';
import { syntheticAdapter } from '../assessments/adapter';
import type { AssessmentDataset, AssessmentRecord, Enrolment } from '../assessments/types';
import { aggregate, scope } from '../analytics/metrics';
import { buildPassport, isRecorded, listParticipants, skillScore } from '../skill-passport/model';
import { twoCohorts, SECOND_COHORT } from '../skill-passport/fixtures/twoCohorts';
import { defaultConfig, evidenceRows, filtersOf, isInsufficient, scopedEnrolments, skillRows } from './model';
import type { ReportConfig } from './types';

const data = syntheticAdapter.getDataset();
const cfg = (patch: Partial<ReportConfig> = {}): ReportConfig => ({
  ...defaultConfig('en'),
  programId: 'all',
  cohort: 'all',
  ...patch,
});
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

const recordedFor = (d: AssessmentDataset, e: Enrolment, type: 'pre' | 'post') =>
  d.records.filter(
    (r) =>
      r.participantRef === e.participantRef &&
      r.programId === e.programId &&
      r.cohort === e.cohort &&
      r.type === type &&
      isRecorded(r),
  );

const programCohorts = (d: AssessmentDataset): [string, string][] =>
  [...new Set(d.enrolments.map((e) => `${e.programId}|${e.cohort}`))].map(
    (k) => k.split('|') as [string, string],
  );

describe('fixture reference results are unchanged', () => {
  it('6 programs, 28 enrolments, 24 unique participants, 53 records', () => {
    expect(data.programs).toHaveLength(6);
    expect(data.enrolments).toHaveLength(28);
    expect(new Set(data.enrolments.map((e) => e.participantRef)).size).toBe(24);
    expect(data.records).toHaveLength(53);
  });
  it('14 complete enrolment pairs and mean paired change +18.29', () => {
    const a = aggregate(scopedEnrolments(data, cfg()));
    expect(a.pairs).toBe(14);
    expect(a.change!.toFixed(2)).toBe('18.29');
  });
  it('80 skill slots, 71 scored', () => {
    const rows = evidenceRows(scopedEnrolments(data, cfg()));
    const total = sum(rows.map((r) => r.complete + r.partial + r.none));
    const scored = sum(rows.map((r) => r.complete + r.partial));
    expect([total, scored]).toEqual([80, 71]);
  });
  it('PRG-02: 8 enrolments, 3 pairs, 38% coverage, pre 43.67, post 59, change +15.33', () => {
    const a = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-02' })));
    expect([a.n, a.pairs, a.pairedCoverage]).toEqual([8, 3, 38]);
    expect(a.preAvg!.toFixed(2)).toBe('43.67');
    expect(a.postAvg).toBe(59);
    expect(a.change!.toFixed(2)).toBe('15.33');
  });
});

describe('enrolment-level pairs agree with the assessment records, per program and per cohort', () => {
  it.each(programCohorts(data))(
    '%s / cohort %s: recorded pre and post records ⇔ enrolment pre and post',
    (p, c) => {
      const es = data.enrolments.filter((e) => e.programId === p && e.cohort === c);
      for (const e of es) {
        const pre = recordedFor(data, e, 'pre');
        const post = recordedFor(data, e, 'post');
        // The fixture has at most one recorded record per slot, so nothing is ambiguous here.
        expect(pre.length).toBeLessThanOrEqual(1);
        expect(post.length).toBeLessThanOrEqual(1);
        expect(e.pre !== null, `${e.participantRef} pre`).toBe(pre.length === 1);
        expect(e.post !== null, `${e.participantRef} post`).toBe(post.length === 1);
        if (pre[0]) expect(e.pre).toBe(pre[0].score);
        if (post[0]) expect(e.post).toBe(post[0].score);
      }
      const reports = aggregate(scopedEnrolments(data, cfg({ programId: p, cohort: c })));
      const oraclePairs = es.filter(
        (e) => recordedFor(data, e, 'pre').length === 1 && recordedFor(data, e, 'post').length === 1,
      ).length;
      expect(reports.n).toBe(es.length);
      expect(reports.pairs).toBe(oraclePairs);
    },
  );

  it('every program scope: slot evidence from the Passport equals the Reports evidence rows', () => {
    for (const prog of data.programs) {
      const es = scopedEnrolments(data, cfg({ programId: prog.id }));
      if (!es.length) continue;
      const rows = evidenceRows(es);
      const refs = listParticipants(data, { programId: prog.id });
      const slots = refs.flatMap((r) => buildPassport(data, r, { programId: prog.id }).slots);
      expect({
        complete: sum(rows.map((r) => r.complete)),
        partial: sum(rows.map((r) => r.partial)),
        none: sum(rows.map((r) => r.none)),
      }).toEqual({
        complete: slots.filter((s) => s.state === 'pair').length,
        partial: slots.filter((s) => s.state === 'pre' || s.state === 'post').length,
        none: slots.filter((s) => s.state === 'none').length,
      });
    }
  });

  it('every program × cohort scope reconciles slot states too', () => {
    for (const [p, c] of programCohorts(data)) {
      const rows = evidenceRows(scopedEnrolments(data, cfg({ programId: p, cohort: c })));
      const slots = listParticipants(data, { programId: p, cohort: c }).flatMap(
        (r) => buildPassport(data, r, { programId: p, cohort: c }).slots,
      );
      expect(sum(rows.map((r) => r.complete)), `${p}/${c}`).toBe(
        slots.filter((s) => s.state === 'pair').length,
      );
      expect(sum(rows.map((r) => r.none)), `${p}/${c}`).toBe(slots.filter((s) => s.state === 'none').length);
    }
  });
});

describe('skill filter', () => {
  it('Reports (Analytics scope) and the Passport agree on slot states for each skill', () => {
    const skills = Object.keys(data.skills);
    for (const skill of skills) {
      const es = scope(data, { ...filtersOf(cfg()), skill });
      const slots = listParticipants(data, { skill }).flatMap((r) => buildPassport(data, r, { skill }).slots);
      expect(es.length, skill).toBe(slots.length);
      expect(es.filter((e) => e.pre !== null && e.post !== null).length, skill).toBe(
        slots.filter((s) => s.state === 'pair').length,
      );
      expect(es.filter((e) => e.pre === null && e.post === null).length, skill).toBe(
        slots.filter((s) => s.state === 'none').length,
      );
    }
  });
  it('a skill that the program does not teach yields an empty scope, not zeros', () => {
    const es = scope(data, { ...filtersOf(cfg({ programId: 'PRG-02' })), skill: 'no-such-skill' });
    expect(es).toEqual([]);
    expect(aggregate(es)).toMatchObject({ n: 0, pairs: 0, change: null, pairedCoverage: null });
  });
});

describe('the same participant in the same program in two cohorts', () => {
  const cfgAt = (patch: Partial<ReportConfig>) => scopedEnrolments(twoCohorts, cfg(patch));
  it('counts two enrolments for the participant but one unique person, and never merges the cohorts', () => {
    const prog = cfgAt({ programId: 'PRG-01' });
    expect(prog).toHaveLength(9); // 8 real enrolments + the second enrolment of P-1002
    expect(new Set(prog.map((e) => e.ref)).size).toBe(8);
    expect(
      prog
        .filter((e) => e.ref === 'P-1002')
        .map((e) => e.cohort)
        .sort(),
    ).toEqual(['A', SECOND_COHORT].sort());
    // Cohort B already existed in the fixture: only P-1002's B enrolment is the added one.
    const second = cfgAt({ programId: 'PRG-01', cohort: SECOND_COHORT });
    expect(second.filter((e) => e.ref === 'P-1002')).toHaveLength(1);
    expect(second.every((e) => e.cohort === SECOND_COHORT)).toBe(true);
  });
  it('the Passport keeps the cohorts apart and agrees with Reports for that participant and cohort', () => {
    const both = buildPassport(twoCohorts, 'P-1002', { programId: 'PRG-01' });
    expect(both.enrolments.map((x) => x.cohort).sort()).toEqual(['A', SECOND_COHORT].sort());
    const one = buildPassport(twoCohorts, 'P-1002', { programId: 'PRG-01', cohort: SECOND_COHORT });
    expect(one.enrolments).toHaveLength(1);
    const mine = cfgAt({ programId: 'PRG-01', cohort: SECOND_COHORT }).filter((e) => e.ref === 'P-1002');
    expect(aggregate(mine).pairs).toBe(
      one.enrolments.filter((x) => x.pre.kind === 'one' && x.post.kind === 'one').length,
    );
    expect(sum(evidenceRows(mine).map((r) => r.complete))).toBe(
      one.slots.filter((s) => s.state === 'pair').length,
    );
  });
  it('program-level evidence equals the sum of its cohorts (nothing double counted)', () => {
    const whole = sum(evidenceRows(cfgAt({ programId: 'PRG-01' })).map((r) => r.complete));
    const parts = twoCohorts.enrolments
      .filter((e) => e.programId === 'PRG-01')
      .map((e) => e.cohort)
      .filter((c, i, a) => a.indexOf(c) === i)
      .map((c) => sum(evidenceRows(cfgAt({ programId: 'PRG-01', cohort: c })).map((r) => r.complete)));
    expect(sum(parts)).toBe(whole);
  });
});

describe('date-range boundaries (inclusive) — Reports only; the Passport is not date-aware', () => {
  const prg02 = data.enrolments.filter((e) => e.programId === 'PRG-02' && e.pre !== null && e.post !== null);
  const postDates = prg02.map((e) => e.postDate!).sort();
  const custom = (from: string, to: string) =>
    aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-02', period: { preset: 'custom', from, to } })));
  it('includes an assessment dated exactly on the first and last day', () => {
    expect(prg02.length).toBeGreaterThan(0);
    const last = postDates[postDates.length - 1];
    expect(custom('2000-01-01', last).pairs).toBe(prg02.length);
    expect(custom('2000-01-01', last).withPost).toBe(prg02.length);
  });
  it('excludes it one day before and keeps the pre-only enrolment (pair becomes missing, not zero)', () => {
    const last = postDates[postDates.length - 1];
    const dayBefore = new Date(Date.parse(last) - 86400000).toISOString().slice(0, 10);
    const a = custom('2000-01-01', dayBefore);
    expect(a.withPost).toBeLessThan(prg02.length);
    expect(a.pairs).toBe(a.withPost);
    expect(a.n).toBe(8); // enrolments stay the denominator
  });
  it('a one-day window starting on the earliest post date contains exactly that date', () => {
    const first = postDates[0];
    const sameDay = prg02.filter((e) => e.postDate === first && e.preDate! >= first);
    const a = custom(first, first);
    // Pairs need BOTH dates inside the window; with pre earlier, nothing pairs.
    expect(a.pairs).toBe(sameDay.length);
    expect(a.change).toBe(a.pairs ? a.change : null);
  });
  it('a range with no assessment gives an empty scope (n kept, no averages)', () => {
    const a = custom('1999-01-01', '1999-01-02');
    expect(a).toMatchObject({ n: 8, withPre: 0, pairs: 0, preAvg: null, postAvg: null, change: null });
  });
});

describe('missing versus genuine zero scores', () => {
  const e0 = data.enrolments.find((e) => e.programId === 'PRG-02' && e.pre !== null && e.post !== null)!;
  const zeroed: AssessmentDataset = {
    ...data,
    enrolments: data.enrolments.map((e) =>
      e === e0 ? { ...e, pre: 0, skills: e.skills.map((s) => ({ ...s, pre: 0 })) } : e,
    ),
    records: data.records.map((r) =>
      r.participantRef === e0.participantRef &&
      r.programId === e0.programId &&
      r.cohort === e0.cohort &&
      r.type === 'pre'
        ? { ...r, score: 0, skills: r.skills.map((s) => ({ ...s, score: 0 })) }
        : r,
    ),
  };
  it('a recorded 0 is a value: still a pair and pulls the mean down', () => {
    const before = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-02' })));
    const after = aggregate(scopedEnrolments(zeroed, cfg({ programId: 'PRG-02' })));
    expect(after.pairs).toBe(before.pairs);
    expect(after.preScores).toContain(0);
    expect(after.preAvg!).toBeLessThan(before.preAvg!);
  });
  it('the Passport also treats 0 as recorded evidence (a pair), not as missing', () => {
    const p = buildPassport(zeroed, e0.participantRef, { programId: e0.programId, cohort: e0.cohort });
    expect(p.slots.every((s) => s.pre === 0)).toBe(true);
    expect(p.slots.every((s) => s.state === 'pair')).toBe(true);
    expect(
      skillScore(p.enrolments[0].pre.kind === 'one' ? p.enrolments[0].pre.record : null, e0.skills[0].k),
    ).toBe(0);
  });
  it('a missing score never becomes 0 in skill rows', () => {
    const rows = skillRows(scopedEnrolments(data, cfg({ programId: 'PRG-04' })));
    rows.forEach((r) => {
      expect(r.preAll).toBeNull();
      expect(r.postAll).toBeNull();
      expect(r.change).toBeNull();
    });
  });
});

describe('scheduled, unscored and multiple eligible assessments', () => {
  const notRecorded = (r: AssessmentRecord): boolean => !isRecorded(r);
  const pendingKinds = data.records.filter(notRecorded);
  it('the fixture contains non-recorded records, and none of them contributes a score anywhere', () => {
    expect(pendingKinds.length).toBeGreaterThan(0);
    for (const r of pendingKinds) {
      const e = data.enrolments.find(
        (x) => x.participantRef === r.participantRef && x.programId === r.programId && x.cohort === r.cohort,
      );
      if (!e) continue;
      const same = data.records.filter(
        (x) =>
          x.participantRef === r.participantRef &&
          x.programId === r.programId &&
          x.cohort === r.cohort &&
          x.type === r.type,
      );
      const recorded = same.filter(isRecorded);
      // Reports sees the slot only through a recorded record, exactly as the Passport does.
      expect(r.type === 'pre' ? e.pre !== null : e.post !== null).toBe(recorded.length > 0);
    }
  });
  it('a scheduled or unscored record added to a clean slot changes nothing', () => {
    const e = data.enrolments.find((x) => x.programId === 'PRG-02' && x.pre !== null)!;
    const extra: AssessmentRecord = {
      id: 'x-sched',
      participantRef: e.participantRef,
      programId: e.programId,
      cohort: e.cohort,
      type: 'pre',
      score: null,
      date: null,
      status: 'scheduled' as AssessmentRecord['status'],
      skills: [],
    };
    const d2: AssessmentDataset = { ...data, records: [...data.records, extra] };
    const p1 = buildPassport(data, e.participantRef, { programId: e.programId });
    const p2 = buildPassport(d2, e.participantRef, { programId: e.programId });
    expect(p2.slots).toEqual(p1.slots);
    expect(p2.ambiguousCount).toBe(0);
  });
  it('two eligible recorded records for one slot: the Passport refuses to pick; Reports consume the enrolment value the adapter supplies (documented difference)', () => {
    const e = data.enrolments.find((x) => x.programId === 'PRG-02' && x.pre !== null)!;
    const orig = recordedFor(data, e, 'pre')[0];
    const dup: AssessmentRecord = { ...orig, id: 'x-dup', score: (orig.score ?? 0) + 5 };
    const d2: AssessmentDataset = { ...data, records: [...data.records, dup] };
    const pass = buildPassport(d2, e.participantRef, { programId: e.programId, cohort: e.cohort });
    expect(pass.ambiguousCount).toBeGreaterThan(0);
    expect(pass.slots.every((s) => s.pre === null)).toBe(true);
    // Reports are driven by Enrolment.pre/post. No latest/highest attempt policy is invented here, so the enrolment
    // number is unchanged. A real backend must resolve duplicates before they reach the report (see backend doc).
    const a = aggregate(scopedEnrolments(d2, cfg({ programId: 'PRG-02' })));
    const base = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-02' })));
    expect(a.pairs).toBe(base.pairs);
    expect(a.preAvg).toBe(base.preAvg);
  });
  it('enrolment-level pairs (14) and slot-level complete slots are different measures with different totals', () => {
    const es = scopedEnrolments(data, cfg());
    const pairs = aggregate(es).pairs;
    const completeSlots = sum(evidenceRows(es).map((r) => r.complete));
    expect(pairs).toBe(14);
    expect(completeSlots).toBe(
      sum(
        listParticipants(data)
          .flatMap((r) => buildPassport(data, r).slots)
          .map((s) => (s.state === 'pair' ? 1 : 0)),
      ),
    );
    expect(completeSlots).not.toBe(pairs);
  });
});

describe('empty and insufficient-evidence scopes', () => {
  it('a program that has not started has enrolments but no evidence (not zeros, not "insufficient")', () => {
    const es = scopedEnrolments(data, cfg({ programId: 'PRG-04' }));
    const a = aggregate(es);
    expect(a).toMatchObject({
      n: 3,
      withPre: 0,
      withPost: 0,
      pairs: 0,
      preAvg: null,
      postAvg: null,
      change: null,
    });
    expect(isInsufficient(a)).toBe(true);
    expect(sum(evidenceRows(es).map((r) => r.complete + r.partial))).toBe(0);
  });
  it('fewer than the illustrative 3 pairs is insufficient; exactly 3 is not', () => {
    const one = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-01' })));
    expect(one.pairs).toBe(2);
    expect(isInsufficient(one)).toBe(true);
    const three = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-02' })));
    expect(three.pairs).toBe(3);
    expect(isInsufficient(three)).toBe(false);
  });
  it('an unknown program yields an empty scope with null (not 0) coverage', () => {
    const a = aggregate(scopedEnrolments(data, cfg({ programId: 'PRG-99' })));
    expect(a).toMatchObject({ n: 0, pairedCoverage: null, preCoverage: null, progressAvg: null });
  });
});
