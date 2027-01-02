import { describe, expect, it } from 'vitest';
import { syntheticAdapter } from '../assessments/adapter';
import type { AssessmentDataset, CohortKey } from '../assessments/types';
import { SAMPLES } from './fixtures/samples';
import {
  coverageOf,
  coverageSegments,
  defaultConfig,
  evidenceRows,
  filterSamples,
  gapRows,
  isInsufficient,
  packBlocks,
  participantRows,
  passportSummary,
  progressBands,
  sampleCoverage,
  scopedEnrolments,
  selectedSections,
  setProgram,
  setType,
  skillRows,
  summarise,
  validate,
  warningsFor,
} from './model';
import { buildPassport, listParticipants } from '../skill-passport/model';
import { MIN_PAIRS } from './shared';
import type { ReportConfig } from './types';

const data = syntheticAdapter.getDataset();
const cfg = (patch: Partial<ReportConfig> = {}): ReportConfig => ({ ...defaultConfig('en'), ...patch });
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
const mean = (xs: number[]) => (xs.length ? sum(xs) / xs.length : null);

describe('configuration', () => {
  it('starts as an aggregate Training Program Report for the default program', () => {
    const c = defaultConfig('ar');
    expect(c).toMatchObject({
      type: 'training',
      programId: 'PRG-02',
      cohort: 'all',
      language: 'ar',
      title: null,
      participantDetail: 'aggregate',
      gapReference: 70,
    });
  });
  it('resets scope for the institutional type and fills a program for types that need one', () => {
    expect(setType(cfg({ cohort: 'D' }), 'institution')).toMatchObject({ programId: 'all', cohort: 'all' });
    expect(setType(cfg({ type: 'institution', programId: 'all' }), 'cohort').programId).toBe('PRG-02');
    expect(setType(cfg({ type: 'compare', programId: 'all' }), 'skillgap').programId).toBe('all');
  });
  it('never keeps a cohort that does not belong to the chosen program', () => {
    expect(setProgram(data, cfg({ cohort: 'D' }), 'PRG-01').cohort).toBe('all');
    expect(setProgram(data, cfg({ cohort: 'D' }), 'PRG-02').cohort).toBe('D');
  });
  it('keeps the section selection per type and always includes required sections', () => {
    const c = cfg({ selection: { training: ['summary'] } });
    expect(selectedSections(c)).toEqual(['summary', 'limits', 'sources']);
    expect(selectedSections(setType(c, 'cohort'))).toEqual([
      'summary',
      'program',
      'coverage',
      'paired',
      'cohorts',
      'limits',
      'sources',
    ]);
    expect(selectedSections(c, 'training')).toEqual(['summary', 'limits', 'sources']);
    expect(selectedSections(cfg({ type: 'ai' }))).toEqual([]);
  });

  describe('validation never silently selects an invalid scope', () => {
    const codes = (c: ReportConfig) => validate(data, c).map((i) => `${i.field}:${i.code}`);
    it('accepts the default configuration', () => expect(codes(cfg())).toEqual([]));
    it('rejects the unavailable AI type', () =>
      expect(codes(cfg({ type: 'ai' }))).toContain('type:type_unavailable'));
    it('requires a specific program for program reports', () => {
      expect(codes(cfg({ programId: 'all' }))).toContain('program:program_required');
      expect(codes(cfg({ type: 'compare', programId: 'all' }))).toEqual([]);
    });
    it('rejects an unknown program and a cohort of another program', () => {
      expect(codes(cfg({ programId: 'PRG-99' }))).toContain('program:program_unknown');
      expect(codes(cfg({ programId: 'PRG-01', cohort: 'D' }))).toContain('cohort:cohort_mismatch');
    });
    it('needs both custom dates, in order', () => {
      const p = (from: string, to: string) => cfg({ period: { preset: 'custom', from, to } });
      expect(codes(p('', '2026-12-01'))).toContain('period:dates_required');
      expect(codes(p('2026-12-02', '2026-12-01'))).toContain('period:dates_order');
      expect(codes(p('2026-01-01', '2026-12-01'))).toEqual([]);
    });
    it('rejects a blank title but allows the generated default', () => {
      expect(codes(cfg({ title: '   ' }))).toContain('title:title_empty');
      expect(codes(cfg({ title: null }))).toEqual([]);
    });
    it('reports an unavailable type as the single problem (no contradictory section error)', () => {
      expect(codes(cfg({ type: 'ai' }))).toEqual(['type:type_unavailable']);
    });
  });
});

describe('metrics against the synthetic dataset', () => {
  it('counts enrolments and unique participants separately (28 vs 24)', () => {
    const es = scopedEnrolments(data, cfg({ type: 'institution', programId: 'all' }));
    const s = summarise(data, es);
    expect(s).toMatchObject({ enrolments: 28, unique: 24, programs: 5 });
    expect(s.agg.pairs).toBe(14);
    expect(s.agg.pairedCoverage).toBe(50);
    expect(coverageOf(es)).toMatchObject({ slots: 80, scored: 71 });
  });

  it('reports the Data Literacy figures shown in the approved design', () => {
    const es = scopedEnrolments(data, cfg());
    const s = summarise(data, es);
    expect(s).toMatchObject({ enrolments: 8, unique: 8, programs: 1 });
    expect(s.agg).toMatchObject({ withPre: 8, withPost: 3, pairs: 3, pairedCoverage: 38, finished: 0 });
    expect(s.agg.preAvg).toBeCloseTo(43.67, 1);
    expect(s.agg.postAvg).toBeCloseTo(59, 5);
    expect(s.agg.change).toBeCloseTo(15.33, 1);
    expect(Math.round(s.agg.progressAvg ?? -1)).toBe(64);
    // Independent averages use different groups and are not paired.
    expect(mean(es.filter((e) => e.pre !== null).map((e) => e.pre as number))).toBeCloseTo(40.5, 5);
  });

  it('matches an independent recomputation for every program × cohort × period (no mismatches)', () => {
    const periods: [ReportConfig['period'], string, string][] = [
      [{ preset: 'all', from: '', to: '' }, '', ''],
      [{ preset: 'h1', from: '', to: '' }, '2026-01-01', '2026-06-30'],
      [{ preset: 'h2', from: '', to: '' }, '2026-07-01', '2026-12-31'],
      [{ preset: 'custom', from: '2026-09-01', to: '2026-11-15' }, '2026-09-01', '2026-11-15'],
    ];
    const inR = (d: string | null, a: string, b: string) => !!d && (!a || d >= a) && (!b || d <= b);
    let checked = 0;
    const programs = ['all', ...data.programs.map((p) => p.id)];
    const cohorts = ['all', ...(Object.keys(data.cohorts) as CohortKey[])];
    for (const programId of programs)
      for (const cohort of cohorts)
        for (const [period, a, b] of periods) {
          const c = cfg({ type: 'compare', programId, cohort, period });
          if (validate(data, c).length) continue;
          const raw = data.enrolments.filter(
            (e) =>
              (programId === 'all' || e.programId === programId) && (cohort === 'all' || e.cohort === cohort),
          );
          const pre = (e: (typeof raw)[number]) => (e.pre !== null && inR(e.preDate, a, b) ? e.pre : null);
          const post = (e: (typeof raw)[number]) =>
            e.post !== null && inR(e.postDate, a, b) ? e.post : null;
          const pairs = raw.filter((e) => pre(e) !== null && post(e) !== null);
          const s = summarise(data, scopedEnrolments(data, c));
          expect([s.enrolments, s.agg.withPre, s.agg.withPost, s.agg.pairs]).toEqual([
            raw.length,
            raw.filter((e) => pre(e) !== null).length,
            raw.filter((e) => post(e) !== null).length,
            pairs.length,
          ]);
          expect(s.unique).toBe(new Set(raw.map((e) => e.participantRef)).size);
          const ch = mean(pairs.map((e) => (post(e) as number) - (pre(e) as number)));
          if (ch === null) expect(s.agg.change).toBeNull();
          else expect(s.agg.change).toBeCloseTo(ch, 9);
          checked++;
        }
    expect(checked).toBeGreaterThan(50);
  });

  it('keeps a missing value out of the means but in the denominator; a genuine zero is evidence', () => {
    const base = data.enrolments.find((e) => e.programId === 'PRG-02')!;
    const mk = (pre: number | null, post: number | null): AssessmentDataset['enrolments'][number] => ({
      ...base,
      pre,
      post,
      preDate: pre === null ? null : '2026-10-10',
      postDate: post === null ? null : '2026-11-10',
      skills: base.skills.map((s) => ({ ...s, pre, post })),
    });
    const d: AssessmentDataset = {
      ...data,
      enrolments: [
        { ...mk(0, 40), participantRef: 'Z-1' },
        { ...mk(50, 60), participantRef: 'Z-2' },
        { ...mk(30, null), participantRef: 'Z-3' },
        { ...mk(null, null), participantRef: 'Z-4' },
      ],
    };
    const es = scopedEnrolments(d, cfg({ programId: base.programId, cohort: 'all' }));
    const s = summarise(d, es);
    expect(s.enrolments).toBe(4);
    expect(s.agg).toMatchObject({ withPre: 3, withPost: 2, pairs: 2 });
    expect(s.agg.preAvg).toBe(25); // (0 + 50) / 2: the zero is included, the missing ones are not
    expect(s.agg.change).toBe(25); // (40 + 10) / 2
    expect(coverageOf(es)).toMatchObject({ scored: 3 * base.skills.length, slots: 4 * base.skills.length });
  });

  it('never merges one program taken in two cohorts', () => {
    const e0 = data.enrolments.find((e) => e.programId === 'PRG-01' && e.cohort === 'A')!;
    const d: AssessmentDataset = {
      ...data,
      enrolments: [...data.enrolments, { ...e0, cohort: 'B' as CohortKey }],
    };
    const a = summarise(d, scopedEnrolments(d, cfg({ programId: 'PRG-01', cohort: 'A' })));
    const b = summarise(d, scopedEnrolments(d, cfg({ programId: 'PRG-01', cohort: 'B' })));
    expect(a.enrolments).toBe(4);
    // The duplicate lives in cohort B only: cohort scopes stay separate, and the participant is counted once overall.
    expect(b.enrolments).toBe(
      summarise(data, scopedEnrolments(data, cfg({ programId: 'PRG-01', cohort: 'B' }))).enrolments + 1,
    );
    const all = summarise(d, scopedEnrolments(d, cfg({ programId: 'PRG-01', cohort: 'all' })));
    expect(all.enrolments).toBe(a.enrolments + b.enrolments);
    expect(all.unique).toBe(
      summarise(data, scopedEnrolments(data, cfg({ programId: 'PRG-01', cohort: 'all' }))).unique,
    );
  });

  it('does not report paired change below three pairs, and says so', () => {
    const es = scopedEnrolments(data, cfg({ programId: 'PRG-01' }));
    const s = summarise(data, es);
    expect(s.agg.pairs).toBeLessThan(MIN_PAIRS);
    expect(isInsufficient(s.agg)).toBe(true);
    expect(isInsufficient(summarise(data, scopedEnrolments(data, cfg())).agg)).toBe(false);
    expect(isInsufficient(summarise(data, scopedEnrolments(data, cfg())).agg, true)).toBe(true);
  });

  it('describes coverage as three exclusive groups that add up to the enrolments', () => {
    for (const programId of data.programs.map((p) => p.id)) {
      const es = scopedEnrolments(data, cfg({ programId }));
      const seg = coverageSegments(summarise(data, es).agg);
      expect(seg.pair + seg.preOnly + seg.none).toBe(es.length);
    }
  });

  it('bands progress without losing an enrolment', () => {
    const es = scopedEnrolments(data, cfg({ type: 'institution', programId: 'all' }));
    const bands = progressBands(es);
    expect(bands.map((b) => b.id)).toEqual(['0-24', '25-49', '50-74', '75-99', '100']);
    expect(sum(bands.map((b) => b.count))).toBe(es.length);
  });

  it('warns about missing data with denominators and never as zero', () => {
    const w = warningsFor(
      data,
      cfg(),
      coverageOf(scopedEnrolments(data, cfg())),
      summarise(data, scopedEnrolments(data, cfg())).agg,
    );
    expect(w.map((x) => x.code)).toEqual(['no_post']);
    expect(w[0].values).toEqual({ n: 5 });
    const none = warningsFor(data, cfg({ programId: 'PRG-04' }), coverageOf([]), summarise(data, []).agg);
    expect(none.map((x) => x.code)).toEqual(['no_enrolments']);
    const up = scopedEnrolments(data, cfg({ programId: 'PRG-04' }));
    expect(
      warningsFor(data, cfg({ programId: 'PRG-04' }), coverageOf(up), summarise(data, up).agg)[0].code,
    ).toBe('not_started');
  });
});

describe('skills, gaps, evidence and participants', () => {
  const all = scopedEnrolments(data, cfg({ type: 'institution', programId: 'all' }));
  it('computes paired skill averages only over skills with both scores', () => {
    for (const r of skillRows(all)) {
      const both = all.flatMap((e) =>
        e.skills.filter((s) => s.k === r.skill && s.pre !== null && s.post !== null),
      );
      expect(r.pairs).toBe(both.length);
      if (both.length)
        expect(r.change).toBeCloseTo(mean(both.map((s) => (s.post as number) - (s.pre as number)))!, 9);
      else expect(r.change).toBeNull();
    }
  });
  it('measures the gap to the illustrative reference level from the chosen basis only', () => {
    const rows = gapRows(all, 'post', 70);
    for (const r of rows) {
      if (r.level === null) expect(r.gap).toBeNull();
      else expect(r.gap).toBeCloseTo(70 - r.level, 9);
    }
    // Largest gap first; skills without a score come last and have no gap (never a gap of zero).
    const gaps = rows.map((r) => r.gap);
    const known = gaps.filter((g): g is number => g !== null);
    expect(known).toEqual([...known].sort((a, b) => b - a));
    expect(gaps.slice(known.length).every((g) => g === null)).toBe(true);
    expect(gapRows(all, 'pre', 85)[0].reference).toBe(85);
  });
  it('counts every program × skill × participant slot once', () => {
    const rows = evidenceRows(all);
    const total = sum(rows.map((r) => r.complete + r.partial + r.none));
    expect(total).toBe(80);
    expect(sum(rows.map((r) => r.complete + r.partial))).toBe(71);
  });
  it('lists pseudonymous references only, sorted, one row per participant', () => {
    const rows = participantRows(all);
    expect(rows.map((r) => r.ref)).toEqual([...rows.map((r) => r.ref)].sort());
    expect(rows).toHaveLength(24);
    expect(sum(rows.map((r) => r.enrolments.length))).toBe(28);
    expect(rows.every((r) => /^P-\d{4}$/.test(r.ref))).toBe(true);
  });

  describe('reconciles with the corrected Phase 10 evidence model (all-time scope)', () => {
    it('classifies every skill slot the same way', () => {
      const refs = listParticipants(data);
      let pair = 0;
      let partial = 0;
      let none = 0;
      let ambiguous = 0;
      for (const ref of refs)
        for (const s of buildPassport(data, ref).slots) {
          if (s.ambiguous) ambiguous++;
          if (s.state === 'pair') pair++;
          else if (s.state === 'none') none++;
          else partial++;
        }
      const rows = evidenceRows(all);
      expect({
        complete: sum(rows.map((r) => r.complete)),
        partial: sum(rows.map((r) => r.partial)),
        none: sum(rows.map((r) => r.none)),
      }).toEqual({ complete: pair, partial, none });
      expect(ambiguous).toBe(0);
    });
    it('counts participants with paired evidence the same way', () => {
      const withPair = listParticipants(data).filter((ref) => buildPassport(data, ref).pairCount > 0).length;
      expect(passportSummary(all)).toEqual({ withPaired: withPair, participants: 24 });
    });
  });
});

describe('sample entries', () => {
  it('computes the paired coverage shown on the overview (scope and period applied)', () => {
    const got = Object.fromEntries(SAMPLES.map((s) => [s.id, sampleCoverage(data, s)]));
    expect(got['S-01']).toEqual({ n: 8, pairs: 2, pct: 25 });
    expect(got['S-02']).toEqual({ n: 8, pairs: 3, pct: 38 });
    expect(got['S-03']).toEqual({ n: 5, pairs: 5, pct: 100 });
    expect(got['S-06']).toEqual({ n: 28, pairs: 14, pct: 50 });
    expect(got['S-07']).toEqual({ n: 3, pairs: 0, pct: 0 });
  });
  it('filters by text, type, program, cohort, period and status', () => {
    const f = (patch = {}) =>
      filterSamples(data, SAMPLES, {
        q: '',
        type: 'all',
        programId: 'all',
        cohort: 'all',
        period: 'all',
        status: 'all',
        ...patch,
      }).map((s) => s.id);
    expect(f()).toHaveLength(8);
    expect(f({ type: 'training' })).toEqual(['S-01', 'S-07']);
    expect(f({ programId: 'PRG-02' })).toEqual(['S-02', 'S-05']);
    expect(f({ cohort: 'D' })).toEqual(['S-05']);
    expect(f({ status: 'ua' })).toEqual(['S-08']);
    expect(f({ period: 'h1' })).toEqual(['S-04']);
    expect(f({ q: 's-06' })).toEqual(['S-06']);
    expect(f({ q: 'data literacy' })).toEqual(['S-02', 'S-05']);
    expect(f({ q: 'zzz' })).toEqual([]);
  });
});

describe('document pagination', () => {
  it('starts a new page when a block does not fit and never drops a block', () => {
    const groups = packBlocks([100, 100, 400, 100], { first: 300, rest: 100, capacity: 700, gap: 20 });
    expect(groups.flat()).toEqual([0, 1, 2, 3]);
    expect(groups.length).toBeGreaterThan(1);
  });
  it('puts an oversized block alone on a page instead of looping', () => {
    expect(packBlocks([2000, 50], { first: 100, rest: 100, capacity: 500, gap: 10 })).toEqual([[0], [1]]);
  });
  it('returns one empty-safe page for no blocks', () => {
    expect(packBlocks([], { first: 100, rest: 100, capacity: 500, gap: 10 })).toEqual([]);
  });
  it('fits everything on one page when heights are unknown (zero)', () => {
    expect(packBlocks([0, 0, 0], { first: 0, rest: 0, capacity: 500, gap: 20 })).toEqual([[0, 1, 2]]);
  });
});
