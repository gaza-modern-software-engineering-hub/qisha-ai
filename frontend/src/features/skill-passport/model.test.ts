import { syntheticAdapter } from '../assessments/adapter';
import type {
  AssessmentDataset,
  AssessmentRecord,
  CohortKey,
  Enrolment,
  SkillKey,
} from '../assessments/types';
import expected from './fixtures/expectedMetrics.json';
import { buildPassport, dataIssues, isRecorded, listParticipants, summarise, type Scope } from './model';

const real = syntheticAdapter.getDataset();

/** Tiny dataset builder for edge cases. The shared fixture is never modified. */
function mini(enrolments: Partial<Enrolment>[], records: Partial<AssessmentRecord>[]): AssessmentDataset {
  return {
    ...real,
    enrolments: enrolments.map((e) => ({
      participantRef: 'P-1',
      programId: 'PRG-01',
      cohort: 'A' as CohortKey,
      progress: 0,
      pre: null,
      preDate: null,
      post: null,
      postDate: null,
      skills: [
        { k: 'communication' as SkillKey, pre: null, post: null },
        { k: 'planning' as SkillKey, pre: null, post: null },
      ],
      ...e,
    })),
    records: records.map((r, i) => ({
      id: `R-${i}`,
      participantRef: 'P-1',
      programId: 'PRG-01',
      cohort: 'A' as CohortKey,
      type: 'pre' as const,
      score: 50,
      date: '2026-10-01',
      status: 'done' as const,
      skills: [
        { key: 'communication' as SkillKey, score: 40 },
        { key: 'planning' as SkillKey, score: 60 },
      ],
      ...r,
    })),
  };
}
const sk = (c: number | null, p: number | null) => [
  { key: 'communication' as SkillKey, score: c },
  { key: 'planning' as SkillKey, score: p },
];

describe('fixture regression against expected-metrics.json', () => {
  const refs = listParticipants(real);
  it('lists the 24 participants', () => {
    expect(refs).toHaveLength(expected.summary.participants);
  });
  it('reproduces the aggregate counts (11 available, 10 partial, 3 unavailable, 39 recorded)', () => {
    expect(summarise(real, refs)).toEqual({
      participants: 24,
      available: 11,
      partial: 10,
      unavailable: 3,
      recordedAssessments: 39,
    });
  });
  it.each(Object.entries(expected.participants))('matches participant %s', (ref, exp) => {
    const p = buildPassport(real, ref);
    expect({
      status: p.status,
      pairs: p.pairCount,
      slots: p.slotCount,
      skills: p.skillsWithAnyScore.length,
      recorded: p.recorded.length,
      latest: p.latestRecordedDate,
    }).toEqual({
      status: exp.status,
      pairs: exp.pairs,
      slots: exp.slots,
      skills: exp.skills,
      recorded: exp.recorded,
      latest: exp.latest,
    });
  });
  it('finds no data-integrity issue in the shared fixture', () => {
    expect(dataIssues(real)).toEqual([]);
  });
});

describe('recorded rule and null vs zero', () => {
  it('a record needs status done AND a non-null overall score', () => {
    const base = mini([{}], [{}]).records[0];
    expect(isRecorded(base)).toBe(true);
    expect(isRecorded({ ...base, status: 'wait' })).toBe(false);
    expect(isRecorded({ ...base, score: null })).toBe(false);
    expect(isRecorded(null)).toBe(false);
  });
  it('a genuine zero is evidence; a null is not', () => {
    const d = mini(
      [{}],
      [
        { id: 'a', type: 'pre', skills: sk(0, null) },
        { id: 'b', type: 'post', skills: sk(0, 70), score: 35 },
      ],
    );
    const p = buildPassport(d, 'P-1');
    const comm = p.slots.find((s) => s.skill === 'communication')!;
    const plan = p.slots.find((s) => s.skill === 'planning')!;
    expect(comm).toMatchObject({ pre: 0, post: 0, state: 'pair', diff: 0 });
    expect(plan).toMatchObject({ pre: null, post: 70, state: 'post', diff: null });
  });
  it('an overall score of 0 still counts as a recorded assessment', () => {
    const d = mini([{}], [{ score: 0, skills: sk(0, 0) }]);
    expect(buildPassport(d, 'P-1').recorded).toHaveLength(1);
  });
  it('a post-only skill never becomes zero or a difference', () => {
    const d = mini([{}], [{ type: 'post', skills: sk(80, null) }]);
    const s = buildPassport(d, 'P-1').slots[0];
    expect(s).toMatchObject({ pre: null, post: 80, state: 'post', diff: null });
  });
  it('difference is post minus pre', () => {
    const d = mini(
      [{}],
      [
        { id: 'a', type: 'pre', skills: sk(40, 60) },
        { id: 'b', type: 'post', skills: sk(55, 50) },
      ],
    );
    const p = buildPassport(d, 'P-1');
    expect(p.slots.map((s) => s.diff)).toEqual([15, -10]);
  });
  it('records that are not recorded contribute no skill score', () => {
    const d = mini([{}], [{ type: 'pre', status: 'sched', score: null, date: '2026-12-01' }]);
    const p = buildPassport(d, 'P-1');
    expect(p.status).toBe('unavailable');
    expect(p.recorded).toHaveLength(0);
  });
});

describe('isolation between programs and cohorts', () => {
  it('does not pair a pre from one cohort with a post from another', () => {
    const d = mini(
      [{ cohort: 'A' }, { cohort: 'B' }],
      [
        { id: 'a', cohort: 'A', type: 'pre' },
        { id: 'b', cohort: 'B', type: 'post' },
      ],
    );
    const p = buildPassport(d, 'P-1');
    expect(p.pairCount).toBe(0);
    const a = p.enrolments.find((e) => e.cohort === 'A')!;
    const b = p.enrolments.find((e) => e.cohort === 'B')!;
    expect(a.slots.every((s) => s.state === 'pre')).toBe(true);
    expect(b.slots.every((s) => s.state === 'post')).toBe(true);
  });
  it('does not pair across programs', () => {
    const d = mini(
      [{ programId: 'PRG-01' }, { programId: 'PRG-02' }],
      [
        { id: 'a', programId: 'PRG-01', type: 'pre' },
        { id: 'b', programId: 'PRG-02', type: 'post' },
      ],
    );
    expect(buildPassport(d, 'P-1').pairCount).toBe(0);
  });
  it('ignores another participant’s records', () => {
    const d = mini([{}], [{ participantRef: 'P-2', type: 'pre' }]);
    expect(buildPassport(d, 'P-1').status).toBe('unavailable');
  });
  it('reports a record whose cohort matches no enrolment as an orphan, never pairs it', () => {
    const d = mini([{ cohort: 'A' }], [{ id: 'x', cohort: 'C', type: 'pre' }]);
    expect(buildPassport(d, 'P-1').status).toBe('unavailable');
    expect(dataIssues(d)).toContainEqual(expect.objectContaining({ kind: 'orphan-record', ids: ['x'] }));
  });
});

describe('duplicates and ambiguity', () => {
  const dup = mini(
    [{}],
    [
      { id: 'pre-1', type: 'pre', skills: sk(40, 40) },
      { id: 'pre-2', type: 'pre', skills: sk(45, 45), date: '2026-10-08' },
      { id: 'post-1', type: 'post', skills: sk(70, 70) },
    ],
  );
  it('does not pick one of several pre assessments', () => {
    const p = buildPassport(dup, 'P-1');
    expect(p.enrolments[0].pre.kind).toBe('ambiguous');
    expect(p.slots.every((s) => s.state === 'post' && s.pre === null && s.diff === null)).toBe(true);
    expect(p.pairCount).toBe(0);
    expect(p.ambiguousCount).toBe(2);
  });
  it('reports the ambiguity as an unresolved data condition', () => {
    expect(dataIssues(dup)).toContainEqual(
      expect.objectContaining({ kind: 'ambiguous-record', ids: ['pre-1', 'pre-2'] }),
    );
  });
  // Development-preview rule (approved for the preview, not a production retake policy):
  // only recorded assessments (done with a score) compete for a slot.
  it.each([
    ['scheduled', { status: 'sched' as const, score: null, date: null }],
    ['awaiting', { status: 'wait' as const, score: null }],
    ['done without a score', { status: 'done' as const, score: null }],
  ])('a %s record does not invalidate the only recorded one, and stays in the history', (_n, other) => {
    const d = mini(
      [{}],
      [
        { id: 'a', type: 'pre' },
        { id: 'b', type: 'pre', ...other },
        { id: 'c', type: 'post', skills: sk(70, 70) },
      ],
    );
    const p = buildPassport(d, 'P-1');
    expect(p.enrolments[0].pre).toMatchObject({ kind: 'one', record: { id: 'a' } });
    expect(p.pairCount).toBe(2);
    expect(p.ambiguousCount).toBe(0);
    expect(p.enrolments[0].records.map((r) => r.id)).toContain('b');
    expect(p.recorded.map((r) => r.id)).not.toContain('b');
    expect(dataIssues(d).filter((x) => x.kind === 'ambiguous-record')).toEqual([]);
  });
  it('keeps a genuine zero when a pending record shares its slot', () => {
    const d = mini(
      [{}],
      [
        { id: 'a', type: 'pre', score: 0, skills: sk(0, 0) },
        { id: 'b', type: 'pre', status: 'sched', score: null, date: null },
      ],
    );
    expect(buildPassport(d, 'P-1').slots.map((x) => x.pre)).toEqual([0, 0]);
  });
  it('leaves the slot empty when nothing recorded exists for it', () => {
    const d = mini([{}], [{ id: 'b', type: 'pre', status: 'sched', score: null, date: null }]);
    const p = buildPassport(d, 'P-1');
    expect(p.enrolments[0].pre.kind).toBe('none');
    expect(p.status).toBe('unavailable');
  });
  it('flags duplicate record ids and keeps the first only', () => {
    const d = mini(
      [{}],
      [
        { id: 'same', type: 'pre' },
        { id: 'same', type: 'post' },
      ],
    );
    expect(dataIssues(d)).toContainEqual(expect.objectContaining({ kind: 'duplicate-record-id' }));
    expect(buildPassport(d, 'P-1').enrolments[0].post.kind).toBe('none');
  });
  it('flags a duplicated enrolment and counts it once', () => {
    const d = mini([{}, {}], [{ type: 'pre' }]);
    expect(dataIssues(d)).toContainEqual(expect.objectContaining({ kind: 'duplicate-enrolment' }));
    expect(buildPassport(d, 'P-1').slotCount).toBe(2);
  });
});

describe('scope, empty scope and missing enrolments', () => {
  it('a participant with no enrolment has an empty, out-of-scope passport', () => {
    const p = buildPassport(real, 'P-9999');
    expect(p).toMatchObject({ inScope: false, slotCount: 0, status: 'unavailable', recorded: [] });
    expect(p.latestRecordedDate).toBeNull();
  });
  it('lists no participant for an unknown program', () => {
    expect(listParticipants(real, { programId: 'PRG-99' })).toEqual([]);
  });
  it('respects program, cohort and skill scope for status and counts', () => {
    const d = mini(
      [
        { programId: 'PRG-01', cohort: 'A' },
        { programId: 'PRG-02', cohort: 'B' },
      ],
      [
        { id: 'a', programId: 'PRG-01', cohort: 'A', type: 'pre', skills: sk(40, null) },
        { id: 'b', programId: 'PRG-01', cohort: 'A', type: 'post', skills: sk(60, null) },
      ],
    );
    const all = buildPassport(d, 'P-1');
    expect(all.status).toBe('partial');
    const first: Scope = { programId: 'PRG-01', cohort: 'A', skill: 'communication' };
    expect(buildPassport(d, 'P-1', first)).toMatchObject({ status: 'available', slotCount: 1, pairCount: 1 });
    expect(buildPassport(d, 'P-1', { programId: 'PRG-02' }).status).toBe('unavailable');
    expect(buildPassport(d, 'P-1', { programId: 'PRG-02', cohort: 'A' }).inScope).toBe(false);
  });
  it('counts recorded assessments inside the skill scope only', () => {
    const d = mini(
      [{}],
      [
        { id: 'a', type: 'pre', skills: sk(40, null) },
        { id: 'b', type: 'post', skills: sk(60, null) },
      ],
    );
    expect(buildPassport(d, 'P-1', { skill: 'planning' }).recorded).toHaveLength(0);
    expect(buildPassport(d, 'P-1', { skill: 'communication' }).recorded).toHaveLength(2);
  });
  it('treats "all" as no filter', () => {
    const a = buildPassport(real, 'P-1002', { programId: 'all', cohort: 'all', skill: 'all' });
    expect(a).toEqual(buildPassport(real, 'P-1002'));
  });
  it('summarise on an empty scope returns zeros without NaN', () => {
    expect(summarise(real, listParticipants(real, { programId: 'PRG-99' }), { programId: 'PRG-99' })).toEqual(
      {
        participants: 0,
        available: 0,
        partial: 0,
        unavailable: 0,
        recordedAssessments: 0,
      },
    );
  });
  it('the unavailable status of a scoped participant is derived inside the scope', () => {
    // P-1013 has two pre-only programs: partial overall.
    const p = buildPassport(real, 'P-1013');
    expect(p.enrolments.length).toBeGreaterThan(1);
    expect(p.status).toBe('partial');
  });
});

describe('documented scenario participants', () => {
  it('P-1022 has no recorded scores (missing data)', () => {
    expect(buildPassport(real, 'P-1022')).toMatchObject({ status: 'unavailable', recorded: [] });
  });
  it('P-1001 is pre-only (insufficient evidence)', () => {
    const p = buildPassport(real, 'P-1001');
    expect(p).toMatchObject({ status: 'partial', pairCount: 0 });
  });
  it('P-1009 mixes one complete and one pre-only program (partial skill history)', () => {
    const p = buildPassport(real, 'P-1009');
    expect(p).toMatchObject({ status: 'partial', pairCount: 3, slotCount: 6 });
  });
  it('P-1002 is complete across several programs', () => {
    const p = buildPassport(real, 'P-1002');
    expect(p.status).toBe('available');
    expect(p.enrolments.length).toBeGreaterThan(1);
  });
});

describe('same program in two cohorts (separate regression fixture)', () => {
  const two = mini(
    [{ cohort: 'A' as CohortKey }, { cohort: 'B' as CohortKey }],
    [
      { id: 'a-pre', cohort: 'A', type: 'pre', skills: sk(10, 20) },
      { id: 'a-post', cohort: 'A', type: 'post', skills: sk(30, 40), date: '2026-10-20' },
      { id: 'b-pre', cohort: 'B', type: 'pre', skills: sk(50, 60), date: '2026-11-01' },
    ],
  );
  it('keeps two enrolments with their own values and never pairs across cohorts', () => {
    const p = buildPassport(two, 'P-1');
    expect(p.enrolments.map((e) => e.cohort)).toEqual(['A', 'B']);
    expect(p.pairCount).toBe(2);
    expect(p.slots.filter((x) => x.cohort === 'B').map((x) => [x.pre, x.post])).toEqual([
      [50, null],
      [60, null],
    ]);
    expect(p.ambiguousCount).toBe(0);
    expect(p.status).toBe('partial');
  });
  it('scopes evidence and counts to one cohort', () => {
    const a = buildPassport(two, 'P-1', { programId: 'PRG-01', cohort: 'A' });
    expect([a.status, a.recorded.length, a.latestRecordedDate]).toEqual(['available', 2, '2026-10-20']);
    const b = buildPassport(two, 'P-1', { programId: 'PRG-01', cohort: 'B' });
    expect([b.status, b.recorded.length, b.latestRecordedDate]).toEqual(['partial', 1, '2026-11-01']);
  });
});
