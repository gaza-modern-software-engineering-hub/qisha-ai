import { buildDashboardModel, median } from './model';
import { syntheticDashboard } from './fixtures/syntheticDashboard';
import { DEFAULT_FILTERS } from './types';

const build = (f: Partial<typeof DEFAULT_FILTERS>) =>
  buildDashboardModel(syntheticDashboard, { ...DEFAULT_FILTERS, ...f });

describe('Synthetic dashboard model', () => {
  it('computes the default (12 months, all programs) KPIs consistently', () => {
    const m = build({});
    expect(m.kpis.participants).toBe(128);
    expect(m.kpis.paired).toBe(112);
    expect(m.kpis.unpaired).toBe(16);
    expect(m.kpis.medianChange).toBe(24);
    expect(m.kpis.completionRate).toBe(86);
    expect(m.cohorts).toHaveLength(6);
  });

  it('keeps participants equal to the sum of program totals and totals equal to the status sum', () => {
    for (const period of ['30d', '90d', '12m'] as const) {
      for (const program of ['all', 'p1', 'p2', 'p3'] as const) {
        const m = build({ period, program });
        const sel = m.progress.filter((p) => program === 'all' || p.program === program);
        expect(m.kpis.participants).toBe(sel.reduce((a, p) => a + p.total, 0));
        const t = m.completionTotals;
        expect(t.completed + t.inProgress + t.notStarted).toBe(m.kpis.participants);
        expect(m.kpis.paired + m.kpis.unpaired).toBe(m.kpis.participants);
        expect(m.kpis.medianChange).toBe(median(m.cohorts.map((c) => c.change)));
        for (const c of m.cohorts) expect(c.change).toBe(c.post - c.pre);
      }
    }
  });

  it('scales with the period', () => {
    expect(build({ period: '90d' }).kpis.medianChange).toBe(23);
    expect(build({ period: '30d' }).kpis.medianChange).toBe(24);
    expect(build({ period: '30d' }).cohorts).toHaveLength(2);
    expect(build({ period: '90d' }).cohorts).toHaveLength(4);
    expect(build({ period: '30d' }).kpis.participants).toBeLessThan(
      build({ period: '90d' }).kpis.participants,
    );
  });

  it('never produces a negative skill gap (documented correction to the handoff)', () => {
    for (const program of ['all', 'p1', 'p2', 'p3'] as const) {
      for (const s of build({ program }).skills) expect(s.gap).toBeGreaterThanOrEqual(0);
    }
    const p1 = build({ program: 'p1' }).skills.find((s) => s.skill === 's5');
    expect(p1?.value).toBeGreaterThan(80);
    expect(p1?.gap).toBe(0);
  });

  it('computes the median of even (rounded half up) and odd lists', () => {
    expect(median([3, 1, 2])).toBe(2);
    expect(median([1, 2, 3, 4])).toBe(3);
  });
});
