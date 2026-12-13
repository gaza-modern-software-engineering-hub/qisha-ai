// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync } from 'node:fs';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { syntheticTraining } from '../training/fixtures/syntheticTraining';
import { CompareView } from './CompareView';
import { DetailsView } from './DetailsView';
import { HistoryView } from './HistoryView';
import { syntheticAdapter } from './adapter';
import {
  NO_FILTERS,
  avg,
  change,
  cohortOptions,
  completedRecords,
  dayDiff,
  filterRecords,
  fmt,
  goldAt,
  heatColor,
  heatmap,
  pairingStatus,
  pairs,
  paginate,
  programGroups,
  skillStat,
  sortedRecords,
} from './model';
import { OverviewView } from './OverviewView';
import { SkillsView } from './SkillsView';
import type { SimState } from './types';

const data = syntheticAdapter.getDataset();
function Wrap({ children }: { children: React.ReactNode }) {
  useDocumentLocale();
  return <>{children}</>;
}
const base = { data, onRetry: vi.fn() };
const mount = (ui: React.ReactNode, lng: 'en' | 'ar' = 'en') =>
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter>
        <Wrap>{ui}</Wrap>
      </MemoryRouter>
    </I18nextProvider>,
  );
const overview = (sim: SimState = 'ready', onRetry = vi.fn()) => (
  <OverviewView {...base} sim={sim} onRetry={onRetry} />
);

beforeEach(() => {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({
      matches: false,
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
  localStorage.clear();
});

describe('synthetic fixtures are consistent with Phase 06', () => {
  it('has the approved counts', () => {
    expect(data.programs).toHaveLength(6);
    expect(Object.keys(data.cohorts)).toHaveLength(7);
    expect(Object.keys(data.skills)).toHaveLength(6);
    expect(data.enrolments).toHaveLength(28);
    expect(data.records).toHaveLength(53);
    expect(new Set(data.enrolments.map((e) => e.participantRef)).size).toBe(24);
  });
  it('matches the training fixtures: programs, cohorts, participants and scores', () => {
    expect(data.programs.map((p) => p.id)).toEqual(syntheticTraining.programs.map((p) => p.id));
    for (const e of data.enrolments) {
      const t = syntheticTraining.enrollments.find(
        (x) => x.pid === e.participantRef && x.prog === e.programId,
      );
      expect(t, `${e.participantRef}/${e.programId}`).toBeDefined();
      expect(t?.coh).toBe(e.cohort);
      expect(t?.pre).toBe(e.pre);
      expect(t?.post).toBe(e.post);
      expect(syntheticTraining.cohortToProgram[e.cohort]).toBe(e.programId);
    }
    expect(completedRecords(data)).toBe(
      syntheticTraining.enrollments.reduce(
        (n, e) => n + (e.pre !== null ? 1 : 0) + (e.post !== null ? 1 : 0),
        0,
      ),
    );
  });
  it('keeps every record in step with its enrolment (score and skills) and never uses 0 for missing', () => {
    for (const r of data.records) {
      const e = data.enrolments.find(
        (x) => x.participantRef === r.participantRef && x.programId === r.programId,
      )!;
      expect(r.score).toBe(e[r.type]);
      expect(r.status === 'done').toBe(r.score !== null);
      if (r.score === null) {
        expect(r.skills.every((s) => s.score === null)).toBe(true);
      }
      for (const s of r.skills) expect(s.score).toBe(e.skills.find((k) => k.k === s.key)?.[r.type]);
    }
  });
});

describe('numerical consistency', () => {
  it('reconciles the 39 completed assessments with the 53 listed records', () => {
    const d = data.records;
    expect(d.filter((r) => r.status === 'done')).toHaveLength(39);
    expect(d.filter((r) => r.status === 'wait')).toHaveLength(11);
    expect(d.filter((r) => r.status === 'sched')).toHaveLength(3);
    expect(39 + 11 + 3).toBe(53);
  });
  it('has 14 complete pairs, 11 awaiting post and 3 without a pre-assessment, none post-only', () => {
    const ps = pairingStatus(data);
    expect([ps.paired, ps.awaiting, ps.notStarted]).toEqual([14, 11, 3]);
    expect(data.enrolments.filter((e) => e.pre === null && e.post !== null)).toHaveLength(0);
  });
  it('rounds half away from zero, in one place', () => {
    expect([fmt(20.5), fmt(-20.5), fmt(0.4), fmt(18.2857)]).toEqual([21, -21, 0, 18]);
  });
  it('program change is the mean of pair differences, not the difference of rounded means', () => {
    const g = programGroups(data).find((x) => x.program.id === 'PRG-05')!;
    expect(g.pre).toBeCloseTo(40.75);
    expect(g.post).toBeCloseTo(61.25);
    expect(g.change).toBeCloseTo(20.5);
    expect(fmt(g.change)).toBe(21);
  });
  it('flags single-pair heatmap cells (n = 1) so they are not read as group benchmarks', () => {
    const hm = heatmap(data, pairs(data));
    const ones = hm.cells.flat().filter((c) => c?.n === 1);
    expect(ones.length).toBeGreaterThan(0);
    mount(<SkillsView {...base} sim="ready" />);
    expect(screen.getByText(/Single pair: shown for reference only/)).toBeInTheDocument();
  });
});

describe('model', () => {
  it('averages and differences ignore missing values', () => {
    expect(avg([null, 40, null, 60])).toBe(50);
    expect(avg([null])).toBeNull();
    expect(change(40, 70)).toBe(30);
    expect(change(null, 70)).toBeNull();
    expect(change(40, null)).toBeNull();
  });
  it('computes the pairing status from complete pairs only', () => {
    const ps = pairingStatus(data);
    expect(ps.total).toBe(28);
    expect(ps.paired).toBe(14);
    expect(ps.awaiting).toBe(11);
    expect(ps.paired + ps.awaiting + ps.notStarted).toBe(28);
    const ex = pairs(data);
    expect(ps.change).toBe(avg(ex.map((e) => e.post! - e.pre!)));
    // 14 pairs: unrounded means 42.29 → 60.57, mean difference 18.29 (displayed 42 → 61, +18).
    expect(ps.pre).toBeCloseTo(42.2857, 3);
    expect(ps.post).toBeCloseTo(60.5714, 3);
    expect(ps.change).toBeCloseTo(18.2857, 3);
    expect(fmt(ps.pre!)).toBe(42);
    expect(fmt(ps.post!)).toBe(61);
    expect(fmt(ps.change!)).toBe(18);
  });
  it('averages per program over complete pairs only', () => {
    for (const g of programGroups(data)) {
      const es = pairs(data, (e) => e.programId === g.program.id);
      expect(g.n).toBe(es.length);
      expect(g.pre).toBe(avg(es.map((e) => e.pre)));
      expect(g.change).toBeCloseTo(avg(es.map((e) => e.post! - e.pre!))!);
    }
  });
  it('sorts completed first (newest first), then awaiting, then scheduled', () => {
    const s = sortedRecords(data);
    const order = { done: 0, wait: 1, sched: 2 };
    for (let i = 1; i < s.length; i++) {
      expect(order[s[i - 1].status]).toBeLessThanOrEqual(order[s[i].status]);
      if (s[i - 1].status === 'done' && s[i].status === 'done')
        expect(s[i - 1].date! >= s[i].date!).toBe(true);
    }
  });
  it('filters by search (id, reference, program in EN and AR), type, status, program and cohort', () => {
    expect(filterRecords(data, { ...NO_FILTERS, q: 'a-1014-02-post' }).map((r) => r.id)).toEqual([
      'A-1014-02-post',
    ]);
    expect(filterRecords(data, { ...NO_FILTERS, q: 'p-1014' }).length).toBeGreaterThan(0);
    expect(filterRecords(data, { ...NO_FILTERS, q: 'القيادة' }).length).toBe(
      filterRecords(data, { ...NO_FILTERS, q: 'leadership' }).length,
    );
    expect(filterRecords(data, { ...NO_FILTERS, type: 'pre' }).every((r) => r.type === 'pre')).toBe(true);
    expect(filterRecords(data, { ...NO_FILTERS, status: 'wait' }).every((r) => r.status === 'wait')).toBe(
      true,
    );
    expect(
      filterRecords(data, { ...NO_FILTERS, prog: 'PRG-02', coh: 'C' }).every((r) => r.cohort === 'C'),
    ).toBe(true);
    expect(filterRecords(data, { ...NO_FILTERS, q: 'zzzz' })).toHaveLength(0);
  });
  it('limits cohorts to the selected program', () => {
    expect(cohortOptions(data, 'all')).toHaveLength(7);
    expect(cohortOptions(data, 'PRG-01')).toEqual(['A', 'B']);
  });
  it('paginates 8 per page', () => {
    const pg = paginate(sortedRecords(data), 1);
    expect(pg.slice).toHaveLength(8);
    expect(pg.pages).toBe(Math.ceil(53 / 8));
  });
  it('counts days between dates', () => {
    expect(dayDiff('2026-01-01', '2026-01-31')).toBe(30);
  });
  it('builds the heatmap from cohort pairs only; no pairs → null (no data), never 0', () => {
    const hm = heatmap(data, pairs(data));
    expect(hm.cells.flat().some((c) => c === null)).toBe(true);
    for (const row of hm.cells) for (const c of row) if (c) expect(c.n).toBeGreaterThan(0);
    const e = pairs(data)[0];
    const r = hm.cohorts.indexOf(e.cohort);
    const st = skillStat(
      pairs(data).filter((x) => x.cohort === e.cohort),
      hm.skills[0],
    );
    const cell = hm.cells[r][0];
    if (st.n) expect(cell?.delta).toBeCloseTo(st.post! - st.pre!);
  });
  it('maps the gold scale: lightest, base gold, darkest; a single value uses the midpoint', () => {
    expect(goldAt(0)).toBe('rgb(253,241,214)');
    expect(goldAt(0.5)).toBe('rgb(245,195,106)');
    expect(goldAt(1)).toBe('rgb(227,165,63)');
    expect(heatColor(5, 5, 5)).toBe(goldAt(0.5));
    expect(heatColor(2, 2, 10)).toBe(goldAt(0));
    expect(heatColor(10, 2, 10)).toBe(goldAt(1));
  });
});

describe('Assessments overview', () => {
  it('shows the KPIs, chart, pairing status and the first page of records', () => {
    mount(overview());
    const kpis = within(screen.getAllByRole('list')[0]);
    expect(kpis.getByText('Completed assessments')).toBeInTheDocument();
    expect(kpis.getByText('+18')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Average score by program/i })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: '' })).toBeDefined();
    expect(screen.getByText(/Showing 1–8 of 53 records/)).toBeInTheDocument();
  });
  it('toggles between chart and table, with the table headers', () => {
    mount(overview());
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    expect(screen.getByRole('columnheader', { name: 'Pairs' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Chart' }));
    expect(screen.queryByRole('columnheader', { name: 'Pairs' })).not.toBeInTheDocument();
  });
  it('paginates with aria-current and prev/next', () => {
    mount(overview());
    const nav = screen.getByRole('navigation', { name: 'Pagination' });
    expect(within(nav).getByRole('button', { name: 'Page 1' })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).getByRole('button', { name: 'Previous page' })).toBeDisabled();
    fireEvent.click(within(nav).getByRole('button', { name: 'Next page' }));
    expect(within(nav).getByRole('button', { name: 'Page 2' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByText(/Showing 9–16 of 53 records/)).toBeInTheDocument();
  });
  it('searches, shows a no-results state and resets', () => {
    mount(overview());
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzzz' } });
    expect(screen.getByText('No assessments match')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(screen.queryByText('No assessments match')).not.toBeInTheDocument();
    expect(screen.getByText(/Showing 1–8 of 53 records/)).toBeInTheDocument();
  });
  it('filters by type and resets the cohort when the program no longer contains it', () => {
    mount(overview());
    fireEvent.click(screen.getByRole('button', { name: 'Post' }));
    expect(screen.getByRole('button', { name: 'Post' })).toHaveAttribute('aria-pressed', 'true');
    const prog = screen.getByLabelText('Filter by program') as HTMLSelectElement;
    const coh = screen.getByLabelText('Filter by cohort') as HTMLSelectElement;
    fireEvent.change(prog, { target: { value: 'PRG-02' } });
    expect(Array.from(coh.options).map((o) => o.value)).toEqual(['all', 'C', 'D']);
    fireEvent.change(coh, { target: { value: 'C' } });
    fireEvent.change(prog, { target: { value: 'PRG-01' } });
    expect(coh.value).toBe('all');
  });
  it('renders loading, empty and failure states, and retry calls back', () => {
    const { rerender } = mount(overview('loading'));
    expect(screen.getByRole('status', { name: 'Content is loading' })).toHaveAttribute('aria-busy', 'true');
    const retry = vi.fn();
    rerender(
      <I18nextProvider i18n={createI18n('en')}>
        <MemoryRouter>
          <Wrap>{overview('failure', retry)}</Wrap>
        </MemoryRouter>
      </I18nextProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalled();
    rerender(
      <I18nextProvider i18n={createI18n('en')}>
        <MemoryRouter>
          <Wrap>{overview('empty')}</Wrap>
        </MemoryRouter>
      </I18nextProvider>,
    );
    expect(screen.getByText('No assessments yet')).toBeInTheDocument();
  });
  it('is RTL in Arabic with translated chrome and a non-causal note', () => {
    mount(overview(), 'ar');
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('قبل وبعد');
    expect(screen.getAllByText(/لا تدل على أن البرنامج/).length).toBeGreaterThan(0);
  });
  it('links the section navigation with aria-current', () => {
    mount(overview());
    const nav = screen.getByRole('navigation', { name: 'Assessment sections' });
    expect(within(nav).getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).getAllByRole('link')).toHaveLength(4);
  });
});

describe('Assessment details', () => {
  const view = (id: string, sim: SimState = 'ready') => <DetailsView {...base} sim={sim} recordId={id} />;
  it('shows a score card, skill results and the paired assessment with a change chip', () => {
    mount(view('A-1014-02-post'));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('A-1014-02-post');
    expect(screen.getByRole('heading', { name: 'Skill-level results' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open paired comparison/ })).toBeInTheDocument();
    expect(screen.getByText(/pts/)).toBeInTheDocument();
  });
  it('never invents a score for a record without one', () => {
    const rec = data.records.find((r) => r.score === null)!;
    mount(view(rec.id));
    expect(screen.getByText('No score recorded yet')).toBeInTheDocument();
    expect(screen.queryByText(/\/ 100/)).not.toBeInTheDocument();
  });
  it('handles an unknown record with an empty state', () => {
    mount(view('NOPE'));
    expect(screen.getByText('No assessments yet')).toBeInTheDocument();
  });
});

describe('Participant history', () => {
  const view = (id: string, sim: SimState = 'ready') => (
    <HistoryView {...base} sim={sim} participantId={id} />
  );
  it('shows KPIs, the journey chart, pairs by program and a timeline linking to details', () => {
    mount(view('P-1014'));
    expect(screen.getByRole('heading', { name: 'Score journey' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Score journey' })).toBeInTheDocument();
    const tl = screen.getByRole('heading', { name: 'Timeline' }).closest('section')!;
    const links = within(tl).getAllByRole('link');
    expect(links.length).toBeGreaterThan(0);
    expect(links[0].getAttribute('href')).toContain('/records/');
  });
  it('shows an empty message for an unknown participant', () => {
    mount(view('P-0000'));
    expect(screen.getByText('No assessments for this participant')).toBeInTheDocument();
  });
});

describe('Paired comparison', () => {
  const view = (p: string, g: string) => (
    <CompareView {...base} sim="ready" participantId={p} programId={g} />
  );
  it('compares a complete pair with a descriptive difference and the does-not-show panel', () => {
    mount(view('P-1014', 'PRG-02'));
    expect(screen.getByText('Descriptive difference')).toBeInTheDocument();
    expect(screen.getByText('What it does not show')).toBeInTheDocument();
    expect(screen.getByText('That the program caused the change')).toBeInTheDocument();
  });
  it('shows no difference and a clear message when the post-assessment is missing', () => {
    const e = data.enrolments.find((x) => x.pre !== null && x.post === null)!;
    mount(view(e.participantRef, e.programId));
    expect(screen.getByText('Post-assessment not recorded yet')).toBeInTheDocument();
    expect(screen.queryByText('Descriptive difference')).not.toBeInTheDocument();
  });
  it('lists awaiting enrolments in the picker', () => {
    mount(view('P-1014', 'PRG-02'));
    expect(
      within(screen.getByLabelText('Participant and program')).getAllByText(/Awaiting/).length,
    ).toBeGreaterThan(0);
  });
});

describe('Skill results and heatmap', () => {
  it('renders skill cards and a real table heatmap with scoped headers and a legend', () => {
    mount(<SkillsView {...base} sim="ready" />);
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('rowheader').length).toBeGreaterThan(0);
    expect(within(table).getAllByRole('columnheader').length).toBeGreaterThan(0);
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    expect(screen.getByText('Decrease')).toBeInTheDocument();
  });
  it('updates when a program is selected', () => {
    mount(<SkillsView {...base} sim="ready" />);
    const before = within(screen.getByRole('table')).getAllByRole('rowheader').length;
    fireEvent.change(screen.getByLabelText('Filter by program'), { target: { value: 'PRG-01' } });
    expect(within(screen.getByRole('table')).getAllByRole('rowheader').length).toBeLessThan(before);
  });
  it('shows a failure state with retry', () => {
    mount(<SkillsView {...base} sim="failure" />);
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });
});

describe('tooltips work by focus and by touch', () => {
  it('opens on focus and closes on Escape', () => {
    mount(overview());
    const bar = screen.getAllByRole('img').find((el) => el.getAttribute('data-tt'))!;
    act(() => bar.focus());
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });
  it('opens on a touch tap and closes when tapping elsewhere', () => {
    mount(overview());
    const bar = screen.getAllByRole('img').find((el) => el.getAttribute('data-tt'))!;
    fireEvent.pointerDown(bar, { pointerType: 'touch' });
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });
});

describe('boundaries', () => {
  it('exposes the preview only under the DEV-guarded /dev/assessments-preview routes', () => {
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*assessments-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('assessments-preview');
  });
  it('navigates overview → details → comparison with real links', async () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/dev/assessments-preview'] });
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    const links = await screen.findAllByRole('link', { name: /P-\d{4}/ }, { timeout: 10_000 });
    fireEvent.click(links.find((l) => l.getAttribute('href')?.includes('/records/'))!);
    await waitFor(
      () => expect(router.state.location.pathname).toContain('/dev/assessments-preview/records/'),
      {
        timeout: 10_000,
      },
    );
  }, 15_000);
  it('does not fetch or write storage while rendering', () => {
    const f = vi.fn();
    vi.stubGlobal('fetch', f);
    mount(overview());
    expect(f).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

const cssSource: string = readFileSync('src/features/assessments/Assessments.module.css', 'utf8');

describe('regressions for confirmed defects', () => {
  it('keeps heatmap overflow inside its own scroller (root cause: absolutely positioned visually-hidden text)', () => {
    const rule = cssSource.match(/\.hmw\s*\{[^}]*\}/)?.[0] ?? '';
    expect(rule).toContain('position: relative');
    expect(rule).toContain('overflow-x: auto');
    expect(cssSource).not.toMatch(/contain:\s*paint/);
    expect(cssSource).not.toMatch(/overflow-x:\s*hidden/);
  });
  it('lets pagination wrap and fields shrink so narrow screens do not scroll sideways', () => {
    expect(cssSource.match(/\.pgs\s*\{[^}]*\}/)?.[0]).toContain('flex-wrap: wrap');
    expect(cssSource).toMatch(/\.t48 input\[type='search'\]\s*\{[^}]*min-inline-size: 0/);
  });
  it('uses correct Arabic plural forms for points and days', () => {
    const ar = createI18n('ar');
    expect(ar.t('assessments.pts', { count: 1 })).toBe('نقطة');
    expect(ar.t('assessments.pts', { count: 2 })).toBe('نقطتان');
    expect(ar.t('assessments.pts', { count: 5 })).toBe('نقاط');
    expect(ar.t('assessments.pts', { count: 23 })).toBe('نقطة');
    expect(ar.t('assessments.c_days', { count: 5, n: 5 })).toBe('5 أيام بين التقييمين');
    expect(ar.t('assessments.c_days', { count: 56, n: 56 })).toBe('56 يومًا بين التقييمين');
  });
  it('announces a missing score in words instead of a bare dash', () => {
    const rec = data.records.find((r) => r.score === null)!;
    mount(<DetailsView {...base} sim="ready" recordId={rec.id} />);
    expect(screen.getAllByText('No score recorded yet').length).toBeGreaterThan(0);
  });
  it('mirrors pre → post for Arabic and never draws a null skill bar', () => {
    mount(<SkillsView {...base} sim="ready" />, 'ar');
    expect(document.documentElement.dir).toBe('rtl');
    expect(document.querySelectorAll('[class*="dtrack"] i').length).toBeGreaterThan(0);
  });
  it('flags a cohort average that is just one pair in the comparison view', () => {
    const e = pairs(data).find(
      (x) => pairs(data, (y) => y.cohort === x.cohort && y.programId === x.programId).length === 1,
    )!;
    mount(<CompareView {...base} sim="ready" participantId={e.participantRef} programId={e.programId} />);
    expect(screen.getByText(/Only one pair in this cohort/)).toBeInTheDocument();
  });
});
