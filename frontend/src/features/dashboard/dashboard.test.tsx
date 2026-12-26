import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { AppShell, SIDEBAR_STORAGE_KEY, PageContent, useShell } from '../../components/shell';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { routes } from '../../app/routes';
import indexSource from '../../app/routes.tsx?raw';
import { Dashboard } from './Dashboard';
import { syntheticDashboard } from './fixtures/syntheticDashboard';
import { DEFAULT_FILTERS, type DashboardFilters, type DashboardStatus } from './types';

function mockMedia(mobile: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({
      matches: media.includes('max-width: 900px') ? mobile : media.includes('reduce'),
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
}

function Toasts() {
  const { notify } = useShell();
  return (
    <button type="button" onClick={() => notify('hello')}>
      notify
    </button>
  );
}

function Harness({ status: forced = 'ready' as DashboardStatus }) {
  useDocumentLocale();
  const [filters, setFilters] = useState<DashboardFilters>(DEFAULT_FILTERS);
  return (
    <AppShell>
      <PageContent>
        <Dashboard
          dataset={syntheticDashboard}
          filters={filters}
          onFiltersChange={setFilters}
          status={forced}
          onResetFilters={() => setFilters(DEFAULT_FILTERS)}
        />
      </PageContent>
      <Toasts />
    </AppShell>
  );
}

function renderDash(lng: 'en' | 'ar' = 'en', status: DashboardStatus = 'ready') {
  return render(
    <I18nextProvider i18n={createI18n(lng)}>
      <Harness status={status} />
    </I18nextProvider>,
  );
}

beforeEach(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 1440 });
  localStorage.clear();
  mockMedia(false);
});
afterEach(() => {
  Reflect.deleteProperty(window, 'matchMedia');
  localStorage.clear();
});

describe('Dashboard rendering', () => {
  it('renders the four KPIs, charts and synthetic notices', () => {
    renderDash();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/Welcome back/);
    expect(screen.getByRole('heading', { name: 'Pre vs post assessment' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Skill gap' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Training progress' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Recent activity' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'AI Insights' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Quick actions' })).toBeInTheDocument();
    expect(screen.getAllByText('128').length).toBeGreaterThan(0);
    expect(screen.getAllByText('112').length).toBeGreaterThan(0);
    expect(screen.getAllByText('86').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/synthetic/i).length).toBeGreaterThan(0);
  });

  it('marks illustrative AI Insights and quick actions as unavailable', () => {
    renderDash();
    const quick = screen.getByRole('heading', { name: 'Quick actions' }).closest('section')!;
    for (const b of within(quick).getAllByRole('button')) expect(b).toHaveAttribute('aria-disabled', 'true');
    const ai = screen.getByRole('heading', { name: 'AI Insights' }).closest('section')!;
    expect(within(ai).getByRole('button')).toHaveAttribute('aria-disabled', 'true');
  });
});

describe('Filters', () => {
  it('recalculates KPIs when the period and program change', async () => {
    renderDash();
    await userEvent.click(screen.getByRole('button', { name: '90 days' }));
    expect(screen.getByRole('button', { name: '90 days' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByText('128')).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole('combobox'), 'p1');
    expect(screen.getByRole('combobox')).toHaveValue('p1');
  });
});

describe('Pre/post chart and table', () => {
  it('switches between chart and an accessible table', async () => {
    renderDash();
    expect(screen.getByRole('button', { name: 'Chart' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByRole('button', { name: 'Table' }));
    expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'true');
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('columnheader').length).toBeGreaterThanOrEqual(4);
    expect(within(table).getAllByRole('rowheader').length).toBe(6);
    expect(table.parentElement).toHaveAccessibleName('Pre vs post assessment');
    await userEvent.click(screen.getByRole('button', { name: 'Chart' }));
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('keeps the chart LTR and exposes labelled, focusable cohort groups', () => {
    renderDash('ar');
    const svg = document.querySelector('[dir="ltr"] svg');
    expect(svg).not.toBeNull();
    const groups = svg!.querySelectorAll('g[role="img"]');
    expect(groups.length).toBe(6);
    expect(groups[0]).toHaveAttribute('tabindex', '0');
    expect(groups[0].getAttribute('aria-label')).toBeTruthy();
  });
});

describe('Loading and empty states', () => {
  it('shows a busy loading state with a status message', () => {
    renderDash('en', 'loading');
    expect(document.querySelector('[aria-busy="true"]')).not.toBeNull();
    expect(screen.getByText('Loading dashboard data')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('shows an empty state with a reset action', () => {
    renderDash('en', 'empty');
    expect(screen.getAllByText('No data for this selection').length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: 'Reset filters' }).length).toBeGreaterThan(0);
  });
});

describe('Sidebar', () => {
  it('collapses, expands and persists the preference', async () => {
    renderDash();
    const toggle = screen.getByRole('button', { name: 'Collapse menu' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await userEvent.click(toggle);
    const expand = screen.getByRole('button', { name: 'Expand menu' });
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe('true');
    await userEvent.click(expand);
    expect(screen.getByRole('button', { name: 'Collapse menu' })).toHaveAttribute('aria-expanded', 'true');
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe('false');
  });

  it('lists every navigation entry in its group; Governance is reachable; unavailable entries are announced', () => {
    renderDash();
    const nav = screen.getByRole('navigation', { name: 'Main navigation' });
    expect(within(nav).getAllByRole('group')).toHaveLength(3);
    for (const name of [
      'Overview',
      'Data Import',
      'Training Programs',
      'Participants',
      'Assessments',
      'Analytics',
      'AI Insights',
      'Skill Passport',
      'Reports',
      'Governance',
    ])
      expect(within(nav).getByRole('button', { name: new RegExp(name) })).toBeInTheDocument();
    const gov = within(nav).getByRole('button', { name: /Governance/ });
    expect(gov).toHaveAttribute('aria-disabled', 'true');
    expect(gov).toHaveTextContent('not available yet');
    expect(within(nav).getByRole('button', { name: /Overview/ })).toHaveAttribute('aria-current', 'page');
  });

  it('shows an unavailable message instead of navigating', async () => {
    renderDash();
    await userEvent.click(screen.getByRole('button', { name: /Reports/ }));
    expect(await screen.findByText(/not part of this phase/)).toBeInTheDocument();
  });

  it('shows an accessible tooltip for a collapsed rail item on keyboard focus', async () => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, 'true');
    renderDash();
    const gov = screen.getByRole('button', { name: /Governance/ });
    act(() => gov.focus());
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent('Governance');
    expect(tip).toHaveTextContent('not available yet');
    expect(gov).toHaveAttribute('aria-describedby', tip.id);
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('tooltip')).not.toBeInTheDocument());
  });
});

describe('Keyboard accessibility', () => {
  it('provides a skip link that moves focus to the main region', async () => {
    renderDash();
    await userEvent.tab();
    const skip = screen.getByRole('link', { name: 'Skip to main content' });
    expect(skip).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('main')).toHaveFocus();
  });

  it('keeps unavailable navigation entries focusable', async () => {
    renderDash();
    const btn = screen.getByRole('button', { name: /Data Import/ });
    btn.focus();
    expect(btn).toHaveFocus();
    expect(btn.tabIndex).toBeGreaterThanOrEqual(0);
  });
});

describe('Language switching', () => {
  it('flips direction and text, and the chart stays LTR', async () => {
    renderDash();
    expect(document.documentElement.dir).toBe('ltr');
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    await waitFor(() => expect(document.documentElement.dir).toBe('rtl'));
    expect(document.documentElement.lang).toBe('ar');
    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('أهلاً بعودتك');
    expect(document.querySelector('[dir="ltr"] svg')).not.toBeNull();
    expect(localStorage.getItem('qisha.locale')).toBe('ar');
  });
});

describe('Mobile drawer', () => {
  it('opens as a modal dialog, traps focus, closes on Escape and restores focus', async () => {
    mockMedia(true);
    renderDash();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const opener = screen.getByRole('button', { name: 'Open menu' });
    await userEvent.click(opener);
    const dlg = await screen.findByRole('dialog');
    expect(dlg).toHaveAttribute('aria-modal', 'true');
    await waitFor(() => expect(within(dlg).getByRole('button', { name: /Overview/ })).toHaveFocus());
    // Tab never leaves the dialog
    for (let i = 0; i < 16; i++) {
      await userEvent.tab();
      expect(dlg.contains(document.activeElement)).toBe(true);
    }
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(opener).toHaveFocus();
  });

  it('closes via the close button', async () => {
    mockMedia(true);
    renderDash();
    await userEvent.click(screen.getByRole('button', { name: 'Open menu' }));
    const dlg = await screen.findByRole('dialog');
    await userEvent.click(within(dlg).getByRole('button', { name: 'Close menu' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});

describe('Routing boundary', () => {
  it('registers the dashboard only as a development preview route, never a production route', () => {
    const flat = JSON.stringify(routes.flatMap((r) => r.children ?? []).map((r) => r.path));
    // Vitest runs with import.meta.env.DEV === true, so the preview exists here and nowhere else.
    expect(flat).toContain('/dev/dashboard-preview');
    expect(flat).not.toMatch(/"\/dashboard"|"\/overview"/);
    // The preview route is only added inside the DEV guard.
    expect(indexSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*dashboard-preview[\s\S]*\]\s*:\s*\[\]/,
    );
  });

  it('keeps the preview reachable via the router in development', async () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/dev/dashboard-preview'] });
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    // The preview chunk is lazy; on a cold transform cache it can exceed the default 1s wait.
    expect(await screen.findByText('DEV PREVIEW', {}, { timeout: 10_000 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  }, 15_000);
});

describe('Mobile drawer background', () => {
  it('makes the page behind the open drawer inert, and restores it on close', async () => {
    mockMedia(true);
    renderDash();
    const opener = screen.getByRole('button', { name: 'Open menu' });
    expect(opener.closest('[inert]')).toBeNull();
    await userEvent.click(opener);
    expect(opener.closest('[inert]')).not.toBeNull();
    await userEvent.keyboard('{Escape}');
    expect(opener.closest('[inert]')).toBeNull();
    expect(opener).toHaveFocus();
  });
});
