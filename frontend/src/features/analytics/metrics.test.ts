import { describe, expect, it } from 'vitest';
import { syntheticAdapter } from '../assessments/adapter';
import { fmt, pairingStatus, programGroups, skillStat, pairs as pairList } from '../assessments/model';
import type { SkillKey } from '../assessments/types';
import expected from './fixtures/expected-metrics.json';
import {
  CHANGE_BINS,
  MIN_PAIRS,
  NO_FILTERS,
  aggregate,
  byCohort,
  byProgram,
  changeDistribution,
  dateRange,
  fmt1,
  round1,
  signed1,
  heatBounds,
  monthly,
  sampleState,
  scope,
  scoreDistribution,
  skillLevel,
  type DatePreset,
  type Filters,
} from './metrics';

const data = syntheticAdapter.getDataset();

interface Scenario {
  filters: { dp?: string; prog?: string; coh?: string; skill?: string; q?: string };
  all: Record<string, number | null>;
  byProgram: Record<string, Record<string, number | null>>;
  byCohort: Record<string, Record<string, number | null>>;
  skillsPostBasis: Record<string, { cur: number | null; n: number }>;
}

const toFilters = (f: Scenario['filters']): Filters => ({
  ...NO_FILTERS,
  datePreset: (f.dp ?? 'all') as DatePreset,
  programId: f.prog ?? '',
  cohort: f.coh ?? '',
  skill: f.skill ?? '',
  query: f.q ?? '',
});

const close = (a: number | null, b: number | null) =>
  a === null || b === null ? a === b : Math.abs(a - b) < 1e-9;

describe('metrics match the independent computation shipped with the handoff', () => {
  for (const sc of (expected as unknown as { scenarios: Scenario[] }).scenarios) {
    it(JSON.stringify(sc.filters), () => {
      const es = scope(data, toFilters(sc.filters));
      const a = aggregate(es);
      const e = sc.all;
      expect([a.n, a.withPre, a.withPost, a.pairs, a.awaiting, a.finished]).toEqual([
        e.n,
        e.wp,
        e.wq,
        e.pairs,
        e.aw,
        e.done,
      ]);
      expect(close(a.preAvg, e.pre)).toBe(true);
      expect(close(a.postAvg, e.post)).toBe(true);
      expect(close(a.change, e.chg)).toBe(true);
      expect(close(a.progressAvg, e.prog)).toBe(true);
      expect(a.pairedCoverage).toBe(e.cov);
      expect(a.preCoverage).toBe(e.pcov);
      for (const [pid, pe] of Object.entries(sc.byProgram)) {
        const g = aggregate(es.filter((x) => x.programId === pid));
        expect(g.pairs).toBe(pe.pairs);
        expect(close(g.change, pe.chg)).toBe(true);
      }
      for (const [cid, ce] of Object.entries(sc.byCohort)) {
        const g = aggregate(es.filter((x) => x.cohort === cid));
        expect(g.pairs).toBe(ce.pairs);
        expect(close(g.change, ce.chg)).toBe(true);
      }
      for (const [k, se] of Object.entries(sc.skillsPostBasis)) {
        const s = skillLevel(es, k as SkillKey, 'post');
        expect(s.n).toBe(se.n);
        expect(close(s.level, se.cur)).toBe(true);
      }
    });
  }
});

describe('consistency with Phases 06 and 07 (same data, same rounding rule)', () => {
  const all = aggregate(scope(data, NO_FILTERS));

  it('reproduces the Phase 07 pairing figures with unrounded means', () => {
    const ps = pairingStatus(data);
    expect(all.n).toBe(28);
    expect(all.pairs).toBe(ps.paired);
    expect(all.awaiting).toBe(ps.awaiting);
    expect(all.change).toBeCloseTo(ps.change as number, 10);
    expect(all.preAvg).toBeCloseTo(42.2857142857, 8);
    expect(all.postAvg).toBeCloseTo(60.5714285714, 8);
  });

  it('displays one whole-number rule everywhere: 42 → 61 with +18 (not 19)', () => {
    expect([fmt(all.preAvg as number), fmt(all.postAvg as number), fmt(all.change as number)]).toEqual([
      42, 61, 18,
    ]);
  });

  it('matches per-program change with Phase 07 (mean of per-pair differences)', () => {
    const p07 = new Map(programGroups(data).map((g) => [g.program.id, g]));
    const mine = byProgram(data, scope(data, NO_FILTERS)).filter((g) => g.agg.pairs > 0);
    expect(mine.map((g) => g.id).sort()).toEqual([...p07.keys()].sort());
    for (const g of mine) expect(g.agg.change).toBeCloseTo(p07.get(g.id)?.change as number, 10);
    // 20.5 rounds to 21 (half away from zero) — the same value Phase 07 shows for PRG-05.
    expect(fmt(mine.find((g) => g.id === 'PRG-05')?.agg.change as number)).toBe(21);
  });

  it('keeps the skill pair counts of Phase 07 when the pair-only statistic is derived from scoped data', () => {
    const es = scope(data, NO_FILTERS);
    const p07 = skillStat(pairList(data), 'communication');
    const bothPairs = es.filter((e) =>
      e.skills.some((s) => s.k === 'communication' && s.pre !== null && s.post !== null),
    );
    expect(bothPairs.length).toBe(p07.n);
    // Phase 08 "level" counts every score on the chosen basis, so pre-basis n is larger (17 vs 11) by design.
    expect(skillLevel(es, 'communication', 'pre').n).toBe(17);
    expect(skillLevel(es, 'communication', 'post').n).toBe(11);
  });

  it('never turns a missing value into 0', () => {
    const es = scope(data, { ...NO_FILTERS, programId: 'PRG-04' });
    const a = aggregate(es);
    expect(a.pairs).toBe(0);
    expect([a.preAvg, a.postAvg, a.change]).toEqual([null, null, null]);
    expect(skillLevel(es, 'communication', 'post').level).toBeNull();
  });
});

describe('sample states, ranges and distributions', () => {
  it('separates "no pairs", "small sample" and "ok"', () => {
    expect([0, 1, 2, MIN_PAIRS, 9].map((n) => sampleState(n))).toEqual([
      'none',
      'small',
      'small',
      'ok',
      'ok',
    ]);
  });

  it('date presets gate each assessment by its own date', () => {
    expect(dateRange({ datePreset: 'd90', dateFrom: '', dateTo: '' })).toEqual({
      from: '2026-09-12',
      to: '2026-12-11',
    });
    const h1 = aggregate(scope(data, { ...NO_FILTERS, datePreset: 'h1' }));
    expect(h1.n).toBe(28);
    expect(h1.pairs).toBeLessThanOrEqual(aggregate(scope(data, NO_FILTERS)).pairs);
  });

  it('the program filter can be ignored (program comparison)', () => {
    const f = { ...NO_FILTERS, programId: 'PRG-01' };
    expect(scope(data, f).length).toBeLessThan(scope(data, f, true).length);
  });

  it('counts every pair into exactly one change band and one record per score', () => {
    const a = aggregate(scope(data, NO_FILTERS));
    expect(changeDistribution(a.changes).reduce((s, v) => s + v, 0)).toBe(a.pairs);
    expect(CHANGE_BINS).toHaveLength(6);
    expect(scoreDistribution(a.preScores).reduce((s, v) => s + v, 0)).toBe(a.preScores.length);
  });

  it('monthly buckets hold scored records only (25 pre + 14 post = 39 completed)', () => {
    const m = monthly(scope(data, NO_FILTERS));
    const pre = Object.values(m).reduce((s, b) => s + b.pre.length, 0);
    const post = Object.values(m).reduce((s, b) => s + b.post.length, 0);
    expect([pre, post]).toEqual([25, 14]);
  });

  it('groups cohorts and anchors the heat scale on values that display as positive', () => {
    const cohorts = byCohort(data, scope(data, NO_FILTERS));
    expect(cohorts.length).toBeGreaterThan(0);
    expect(heatBounds([0.2, -3, 14, 25])).toEqual({ min: 14, max: 25 });
    expect(heatBounds([0, -1])).toEqual({ min: null, max: null });
  });
});

describe('hybrid display policy: whole numbers in summaries, one decimal in detail, full precision underneath', () => {
  it('rounds halves away from zero to one decimal and never shows negative zero', () => {
    expect(fmt1(20.5)).toBe('20.5');
    expect(fmt1(18.2857)).toBe('18.3');
    expect(fmt1(42)).toBe('42.0');
    expect(round1(-0.04)).toBe(0);
    expect(fmt1(-0.04)).toBe('0.0');
    expect(signed1(-0.05)).toBe('−0.1');
    expect(signed1(0.04)).toBe('0.0');
    expect(signed1(16.5)).toBe('+16.5');
    expect(fmt1(null)).toBe('—');
  });
  it('keeps full precision in the aggregate and rounds only for display', () => {
    const a = aggregate(scope(data, NO_FILTERS));
    expect(a.change).toBeCloseTo(18.2857142857, 8);
    expect(a.change).not.toBe(Math.round(a.change as number));
    expect(fmt(a.change as number)).toBe(18);
    expect(fmt1(a.change)).toBe('18.3');
  });
  it('PRG-05 is 20.5 in detail and +21 in summaries (documented half-up display difference)', () => {
    const g = byProgram(data, scope(data, NO_FILTERS)).find((x) => x.id === 'PRG-05')!;
    expect(g.agg.change).toBe(20.5);
    expect(fmt(g.agg.change as number)).toBe(21);
    expect(fmt1(g.agg.change)).toBe('20.5');
  });
  it('"vs program" is the unrounded difference, and its one-decimal display reconciles with the one-decimal values', () => {
    const es = scope(data, NO_FILTERS);
    const cohort = byCohort(data, es).find((x) => x.id === 'C')!;
    const program = byProgram(data, es).find((x) => x.id === data.cohorts.C.programId)!;
    const diff = (cohort.agg.change as number) - (program.agg.change as number);
    expect(diff).toBeCloseTo(1.1667, 3);
    expect(signed1(diff)).toBe('+1.2');
    // whole-number summaries would suggest +2 (17 − 15); the exact difference is +1.2, never recomputed from rounded values
    expect(fmt(cohort.agg.change as number) - fmt(program.agg.change as number)).toBe(2);
    expect(round1(cohort.agg.change as number) - round1(program.agg.change as number)).toBeCloseTo(1.2, 10);
  });
});
