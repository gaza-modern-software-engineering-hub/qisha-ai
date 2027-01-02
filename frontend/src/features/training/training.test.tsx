import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { syntheticTraining as data } from './fixtures/syntheticTraining';
import {
  assessmentsRecorded,
  avg,
  cohortGroups,
  cohortOptions,
  filterParticipants,
  filterPrograms,
  paginate,
  participantIds,
  programStats,
} from './model';
import { ParticipantView, ParticipantsView } from './ParticipantViews';
import { ProgramView } from './ProgramView';
import { ProgramsView } from './ProgramsView';
import type { SimState } from './types';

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
const programs = (sim: SimState = 'ready', onRetry = vi.fn()) => (
  <ProgramsView {...base} sim={sim} onRetry={onRetry} />
);
const program = (id: string, sim: SimState = 'ready') => <ProgramView {...base} sim={sim} programId={id} />;
const participants = (sim: SimState = 'ready') => <ParticipantsView {...base} sim={sim} />;
const profile = (id: string, sim: SimState = 'ready') => (
  <ParticipantView {...base} sim={sim} participantId={id} />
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

describe('synthetic fixtures and model', () => {
  it('has 6 programs, 24 participants and 28 enrollments', () => {
    expect(data.programs).toHaveLength(6);
    expect(participantIds(data)).toHaveLength(24);
    expect(data.enrollments).toHaveLength(28);
    expect(assessmentsRecorded(data)).toBe(39);
    expect(avg(data.enrollments.map((e) => e.progress))).toBe(68);
  });
  it('averages ignore missing values and never treat them as 0', () => {
    expect(avg([null, 40, null, 60])).toBe(50);
    expect(avg([null, null])).toBeNull();
    const s = programStats(data, 'PRG-04');
    expect(s.pre).toBeNull();
    expect(s.post).toBeNull();
    expect(s.n).toBe(3);
    expect(programStats(data, 'PRG-06').n).toBe(0);
  });
  it('filters programs by status and text', () => {
    expect(filterPrograms(data, '', 'active')).toHaveLength(2);
    expect(filterPrograms(data, 'data lit', 'all').map((p) => p.id)).toEqual(['PRG-02']);
    expect(filterPrograms(data, 'الإلمام', 'all')).toHaveLength(1);
    expect(filterPrograms(data, 'zzz', 'all')).toHaveLength(0);
  });
  it('filters participants, makes cohorts depend on the program and pages by 8', () => {
    expect(filterParticipants(data, { q: '', prog: 'all', coh: 'all' })).toHaveLength(24);
    expect(filterParticipants(data, { q: '1009', prog: 'all', coh: 'all' })).toEqual(['P-1009']);
    expect(cohortOptions(data, 'PRG-01')).toEqual(['A', 'B']);
    expect(cohortOptions(data, 'all')).toHaveLength(7);
    const all = filterParticipants(data, { q: '', prog: 'all', coh: 'all' });
    expect(paginate(all, 1)).toMatchObject({ pages: 3, from: 0, to: 8 });
    expect(paginate(all, 3)).toMatchObject({ from: 16, to: 24 });
    expect(paginate(all, 99).page).toBe(3);
  });
  it('shows a cohort pre/post only from recorded values', () => {
    const g = cohortGroups(programStats(data, 'PRG-01'));
    expect(g.map((x) => [x.c, x.pre, x.post])).toEqual([
      ['A', 39, 67],
      ['B', 42, 53],
    ]);
  });
});

describe('Programs overview', () => {
  it('renders KPIs, six cards and an unavailable New program action', () => {
    mount(programs());
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Every program');
    expect(within(screen.getByRole('list')).getAllByRole('listitem')).toHaveLength(4);
    expect(screen.getAllByRole('article')).toHaveLength(6);
    const btn = screen.getByRole('button', { name: /New program/ });
    expect(btn).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('status')).toHaveTextContent('Showing 6 of 6 programs');
  });
  it('focuses the page heading on mount', () => {
    mount(programs());
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus();
  });
  it('filters by status, searches, shows no-match with reset, and switches to the table', () => {
    mount(programs());
    fireEvent.click(screen.getByRole('button', { name: 'Completed' }));
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Completed' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search programs' }), {
      target: { value: 'nothing here' },
    });
    expect(screen.getByText('No programs match')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(screen.getAllByRole('article')).toHaveLength(6);
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    const table = screen.getByRole('region', { name: 'Programs table' });
    expect(within(table).getAllByRole('row')).toHaveLength(7);
    expect(within(table).getAllByRole('link', { name: /View details/ })).toHaveLength(6);
  });
  it('shows loading, empty and failure states, and retries', () => {
    const onRetry = vi.fn();
    const { unmount } = mount(programs('loading'));
    expect(screen.getByRole('status', { name: 'Content is loading' })).toHaveAttribute('aria-busy', 'true');
    unmount();
    const empty = mount(programs('empty'));
    expect(screen.getByText('No programs yet')).toBeInTheDocument();
    empty.unmount();
    mount(programs('failure', onRetry));
    expect(screen.getByRole('alert')).toHaveTextContent('Programs could not be loaded');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
  it('links each program to its details', () => {
    mount(programs());
    expect(screen.getByRole('link', { name: 'Data Literacy' })).toHaveAttribute(
      'href',
      '/dev/training-preview/programs/PRG-02',
    );
  });
});

describe('Program details', () => {
  it('shows breadcrumb, hero, tabs and the non-causal note', () => {
    mount(program('PRG-01'));
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Leadership Essentials');
    expect(screen.getByRole('tablist', { name: 'Program sections' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Participants/ })).toHaveTextContent('8');
    expect(screen.getByText(/do not show that the program caused any change/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Edit program/ })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('button', { name: /Export/ })).toHaveAttribute('aria-disabled', 'true');
  });
  it('switches tabs with roving tabindex and keyboard (LTR)', () => {
    mount(program('PRG-01'));
    const tabs = screen.getAllByRole('tab');
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    expect(tabs[1]).toHaveAttribute('tabindex', '-1');
    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    expect(screen.getByRole('tab', { name: 'Assessments' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Assessments' }), { key: 'End' });
    expect(screen.getByRole('tab', { name: 'Activity' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Activity' }), { key: 'Home' });
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', 'training-tab-ov');
  });
  it('mirrors arrow keys in RTL', () => {
    mount(program('PRG-01'), 'ar');
    const first = screen.getAllByRole('tab')[0];
    fireEvent.keyDown(first, { key: 'ArrowLeft' });
    expect(screen.getAllByRole('tab')[1]).toHaveAttribute('aria-selected', 'true');
    expect(document.documentElement.dir).toBe('rtl');
  });
  it('toggles the chart to an accessible table and shows 0–100 axis labels', () => {
    mount(program('PRG-01'));
    expect(screen.getAllByRole('img', { name: /Cohort A: Pre 39, Post 67/ })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    const table = screen.getByRole('region', { name: 'Pre and post assessments' });
    expect(within(table).getByText('Cohort A')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Chart' }));
    const axis = screen.getByText('100').parentElement as HTMLElement;
    expect(Array.from(axis.children).map((c) => c.textContent)).toEqual(['100', '75', '50', '25', '0']);
  });
  it('marks a missing post score as not recorded, never 0 (assessments tab)', () => {
    mount(program('PRG-01'));
    fireEvent.click(screen.getByRole('tab', { name: 'Assessments' }));
    const row = screen.getAllByRole('listitem').find((r) => r.textContent?.includes('P-1001'))!;
    const tip = JSON.parse(row.getAttribute('data-tt') ?? '{}') as { r: [string, string][] };
    expect(tip.r).toContainEqual(['Post-assessment', 'Post not recorded yet']);
    expect(row).toHaveTextContent('37');
    expect(row).toHaveTextContent('—');
  });
  it('lists participants with profile links and an unavailable Add participant', () => {
    mount(program('PRG-01'));
    fireEvent.click(screen.getByRole('tab', { name: /Participants/ }));
    const table = screen.getByRole('region', { name: 'Participants in this program' });
    expect(within(table).getAllByRole('row')).toHaveLength(9);
    expect(within(table).getByRole('link', { name: 'P-1002' })).toHaveAttribute(
      'href',
      '/dev/training-preview/participants/P-1002',
    );
    expect(screen.getByRole('button', { name: /Add participant/ })).toHaveAttribute('aria-disabled', 'true');
  });
  it('handles the draft program with natural empty states', () => {
    mount(program('PRG-06'));
    expect(screen.getByText('Not scheduled')).toBeInTheDocument();
    expect(screen.getByText('No participants enrolled')).toBeInTheDocument();
    expect(screen.getAllByText('No assessment data yet').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('tab', { name: 'Activity' }));
    expect(screen.getByText('No activity yet')).toBeInTheDocument();
  });
  it('handles an upcoming program whose pre/post are all missing', () => {
    mount(program('PRG-04'));
    expect(screen.getAllByText('No assessment data yet').length).toBeGreaterThan(0);
  });
  it('shows loading and failure states and an unknown program', () => {
    const a = mount(program('PRG-01', 'loading'));
    expect(screen.getByRole('status', { name: 'Content is loading' })).toBeInTheDocument();
    a.unmount();
    const b = mount(program('PRG-01', 'failure'));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    b.unmount();
    mount(program('PRG-99'));
    expect(screen.getAllByText('No programs match').length).toBeGreaterThan(0);
  });
  it('shows an accessible tooltip on keyboard focus and hides it on Escape', () => {
    mount(program('PRG-01'));
    const row = screen.getAllByText('Cohort A', { selector: 'div' })[0].closest('[data-tt]') as HTMLElement;
    fireEvent.focus(row);
    expect(screen.getByRole('tooltip')).toHaveTextContent('Cohort A');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });
});

describe('Participants overview', () => {
  it('pages over the fixtures: 8 per page, 3 pages, ends disabled', () => {
    mount(participants());
    const region = screen.getByRole('region', { name: 'Participants table' });
    expect(within(region).getAllByRole('row')).toHaveLength(9);
    expect(screen.getByText(/Showing 1–8 of 24 participants/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(screen.getByText(/Showing 9–16 of 24 participants/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Page 2' })).toHaveAttribute('aria-current', 'page');
    fireEvent.click(screen.getByRole('button', { name: 'Page 3' }));
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
    expect(screen.getByRole('navigation', { name: 'Pagination' })).toBeInTheDocument();
  });
  it('searches by reference, resets to page 1 and shows a no-match state with reset', () => {
    mount(participants());
    fireEvent.click(screen.getByRole('button', { name: 'Page 2' }));
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'P-1009' } });
    expect(screen.getByText(/Showing 1–1 of 1 participants/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'P-9999' } });
    expect(screen.getByText('No participants match')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(screen.getByText(/Showing 1–8 of 24 participants/)).toBeInTheDocument();
  });
  it('limits cohorts to the chosen program and drops an incompatible cohort', () => {
    mount(participants());
    const prog = screen.getByRole('combobox', { name: 'Filter by program' });
    const coh = screen.getByRole('combobox', { name: 'Filter by cohort' });
    expect(within(coh).getAllByRole('option')).toHaveLength(8);
    fireEvent.change(coh, { target: { value: 'E' } });
    expect(screen.getByText(/of 5 participants|of 5 /)).toBeInTheDocument();
    fireEvent.change(prog, { target: { value: 'PRG-01' } });
    expect(within(coh).getAllByRole('option')).toHaveLength(3);
    expect(coh).toHaveValue('all');
    fireEvent.change(coh, { target: { value: 'B' } });
    expect(screen.getByText(/Showing 1–4 of 4 participants/)).toBeInTheDocument();
  });
  it('shows loading, empty and failure states', () => {
    const a = mount(participants('loading'));
    expect(screen.getByRole('status', { name: 'Content is loading' })).toBeInTheDocument();
    a.unmount();
    const b = mount(participants('empty'));
    expect(screen.getByText('No participants yet')).toBeInTheDocument();
    b.unmount();
    mount(participants('failure'));
    expect(screen.getByRole('alert')).toHaveTextContent('Participants could not be loaded');
  });
});

describe('Participant profile', () => {
  it('shows the two programs, KPIs, history and the locked Skill Passport placeholder', () => {
    mount(profile('P-1009'));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Participant P-1009');
    expect(screen.getAllByRole('link', { name: 'Data Literacy' }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('link', { name: 'Customer Service Excellence' }).length).toBeGreaterThan(0);
    const history = screen.getByRole('region', { name: 'Assessment history' });
    expect(within(history).getAllByRole('row')).toHaveLength(4);
    expect(screen.getByText(/do not show that the program caused any change/i)).toBeInTheDocument();
    const passport = screen.getByRole('button', { name: /Preview unavailable/ });
    expect(passport).toHaveAttribute('aria-disabled', 'true');
    expect(screen.queryByText(/risk|prediction/i)).not.toBeInTheDocument();
  });
  it('marks a missing post score in the before/after chart', () => {
    mount(profile('P-1009'));
    const rows = screen.getAllByRole('listitem').filter((r) => r.hasAttribute('data-tt'));
    const tips = rows.map((r) => JSON.parse(r.getAttribute('data-tt')!) as { r: [string, string][] });
    expect(tips.some((t) => t.r.some((x) => x[1] === 'Post not recorded yet'))).toBe(true);
  });
  it('shows empty for an unknown reference, plus loading and failure', () => {
    const a = mount(profile('P-0000'));
    expect(screen.getByText('No programs linked')).toBeInTheDocument();
    a.unmount();
    const b = mount(profile('P-1009', 'loading'));
    expect(screen.getByRole('status', { name: 'Content is loading' })).toBeInTheDocument();
    b.unmount();
    mount(profile('P-1009', 'failure'));
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });
  it('renders in Arabic RTL with Latin numerals isolated', () => {
    mount(profile('P-1009'), 'ar');
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('المشارك');
    expect(screen.getByRole('heading', { level: 1 }).querySelector('bdi')).toHaveAttribute('dir', 'ltr');
  });
});

describe('Routing boundary and navigation', () => {
  it('registers the four views only inside the DEV guard', () => {
    const flat = JSON.stringify(routes.flatMap((r) => r.children ?? []).map((r) => r.path));
    for (const p of ['programs', 'programs/:programId', 'participants', 'participants/:participantId'])
      expect(flat).toContain(`/dev/training-preview/${p}`);
    expect(flat).not.toMatch(/"\/programs"|"\/participants"/);
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*training-preview[\s\S]*\]\s*:\s*\[\]/,
    );
  });
  it('navigates programs → details → profile → participants and back using real links', async () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/dev/training-preview/programs'] });
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    expect(await screen.findByRole('heading', { level: 1, name: /Every program/ })).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole('link', { name: 'Leadership Essentials' })));
    expect(await screen.findByRole('heading', { level: 1, name: 'Leadership Essentials' })).toHaveFocus();
    fireEvent.click(screen.getByRole('tab', { name: /Participants/ }));
    await act(async () => fireEvent.click(screen.getByRole('link', { name: 'P-1002' })));
    expect(await screen.findByRole('heading', { level: 1, name: /Participant P-1002/ })).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole('link', { name: 'Participants' })));
    expect(
      await screen.findByRole('heading', { level: 1, name: /Participants, in one place/ }),
    ).toBeInTheDocument();
    // Sidebar: both entries are available in development previews only and mark the current screen.
    const nav = screen.getByRole('navigation', { name: 'Main navigation' });
    expect(within(nav).getByRole('button', { name: /Participants/ })).toHaveAttribute('aria-current', 'page');
    await act(async () => fireEvent.click(within(nav).getByRole('button', { name: /Training Programs/ })));
    expect(await screen.findByRole('heading', { level: 1, name: /Every program/ })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/dev/training-preview/programs');
  });
});

describe('Safety boundaries', () => {
  it('performs no network or storage writes while browsing', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    mount(programs());
    fireEvent.click(screen.getByRole('button', { name: /New program/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(setItem).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
    setItem.mockRestore();
  });
});
