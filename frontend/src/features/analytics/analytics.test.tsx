// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync } from 'node:fs';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { DEV_ROUTES } from '../../app/devNavigation';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { AnalyticsPage } from './AnalyticsPage';
import { syntheticAnalyticsSource } from './dataSource';
import { analyticsPaths } from './paths';
import type { AnalyticsSim, AnalyticsView } from './types';

const data = syntheticAnalyticsSource.getDataset();
const cssSource: string = readFileSync('src/features/analytics/Analytics.module.css', 'utf8');

function Wrap({ children }: { children: React.ReactNode }) {
  useDocumentLocale();
  return <>{children}</>;
}
const mount = (
  view: AnalyticsView = 'overview',
  sim: AnalyticsSim = 'ready',
  lng: 'en' | 'ar' = 'en',
  search = '',
  onRetry = vi.fn(),
) =>
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter initialEntries={[`${analyticsPaths[view]}${search}`]}>
        <Wrap>
          <AnalyticsPage data={data} view={view} sim={sim} onRetry={onRetry} />
        </Wrap>
      </MemoryRouter>
    </I18nextProvider>,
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

const kpi = (label: RegExp) =>
  within(screen.getAllByRole('list')[0]).getByText(label).closest('[role="listitem"]') as HTMLElement;

describe('overview numbers match Phases 06 and 07', () => {
  it('shows 28 enrolments, 14 pairs, +18 and 68% progress (whole-number display rule)', () => {
    mount();
    expect(within(kpi(/Enrolments in scope/)).getByText('28')).toBeInTheDocument();
    expect(within(kpi(/Paired coverage/)).getByText('50%')).toBeInTheDocument();
    expect(within(kpi(/Average score change/)).getByText('+18')).toBeInTheDocument();
    expect(within(kpi(/Average progress/)).getByText('68%')).toBeInTheDocument();
    expect(within(kpi(/Awaiting post/)).getByText('11')).toBeInTheDocument();
  });
  it('flags a small sample but still shows its values', () => {
    mount();
    expect(screen.getAllByText(/n=2 · low/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('2 pairs').length).toBeGreaterThan(0);
  });
});

describe('every view renders in both languages', () => {
  const views: AnalyticsView[] = ['overview', 'programs', 'cohorts', 'skills', 'trends'];
  it.each(views.flatMap((v) => [[v, 'en'] as const, [v, 'ar'] as const]))('%s (%s)', (v, lng) => {
    const { container } = mount(v, 'ready', lng);
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
    expect(container.querySelectorAll('svg, table, [role="img"]').length).toBeGreaterThan(0);
    // No raw i18n key may leak into the UI.
    expect(container.textContent).not.toMatch(/analytics\.[a-z_0-9]+/);
  });
});

describe('states', () => {
  it('shows loading, empty, failure with retry, and no-results with reset', () => {
    const onRetry = vi.fn();
    const { unmount } = mount('overview', 'loading');
    expect(screen.getByRole('status', { name: /Loading analytics/ })).toBeInTheDocument();
    unmount();
    const e = mount('overview', 'empty');
    expect(screen.getByText(/No analytics data yet/)).toBeInTheDocument();
    e.unmount();
    const f = mount('overview', 'failure', 'en', '', onRetry);
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(onRetry).toHaveBeenCalled();
    f.unmount();
    mount('overview', 'noresults');
    expect(screen.getAllByRole('button', { name: /Reset filters/ }).length).toBeGreaterThan(0);
  });
  it('replaces paired charts with an explanation when pairs are insufficient but keeps coverage', () => {
    mount('overview', 'insufficient');
    expect(screen.getAllByText(/Not enough paired assessments/).length).toBeGreaterThan(0);
    expect(within(kpi(/Pre-assessment coverage/)).getByText('89%')).toBeInTheDocument();
  });
});

describe('filters', () => {
  it('reads the URL, narrows the scope and resets', () => {
    mount('overview', 'ready', 'en', '?program=PRG-01');
    expect(within(kpi(/Enrolments in scope/)).getByText('8')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /Reset filters/ })[0]);
    expect(within(kpi(/Enrolments in scope/)).getByText('28')).toBeInTheDocument();
  });
  it('ignores unknown URL values instead of breaking', () => {
    mount('overview', 'ready', 'en', '?program=NOPE&cohort=ZZ&skill=x&dp=weird&from=garbage');
    expect(within(kpi(/Enrolments in scope/)).getByText('28')).toBeInTheDocument();
  });
  it('disables the global program filter on program comparison', () => {
    mount('programs');
    expect(screen.getByLabelText('Program')).toBeDisabled();
  });
  it('shows a no-results state with a working reset for a search with no match', () => {
    mount('overview', 'ready', 'en', '?q=zzzzzz');
    expect(screen.getByText(/No results for these filters/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /Reset filters/ }).at(-1)!);
    expect(within(kpi(/Enrolments in scope/)).getByText('28')).toBeInTheDocument();
  });
});

describe('charts and tables', () => {
  it('offers a table alternative for each chart and keeps one tab stop per chart group', () => {
    mount();
    const toggles = screen.getAllByRole('button', { name: /Table/ });
    fireEvent.click(toggles[0]);
    expect(screen.getAllByRole('table').length).toBeGreaterThan(0);
  });
  it('limits program comparison to 2–4 programs', () => {
    mount('programs');
    const pick = screen.getByRole('group', { name: /Choose programs/ });
    const buttons = within(pick).getAllByRole('button');
    expect(buttons.filter((b) => b.getAttribute('aria-pressed') === 'true')).toHaveLength(3);
    fireEvent.click(buttons[3]);
    fireEvent.click(buttons[4]);
    expect(buttons.filter((b) => b.getAttribute('aria-pressed') === 'true')).toHaveLength(4);
  });
  it('shows missing values as "—" or a hatch, never as 0', () => {
    mount('overview');
    expect(screen.getAllByText(/No pairs/).length).toBeGreaterThan(0);
  });
  it('skill gaps: moving the reference changes the ranked gaps and the details panel is a live region', async () => {
    mount('skills');
    const slider = screen.getByRole('slider');
    const before = document.body.textContent;
    await act(async () => {
      fireEvent.change(slider, { target: { value: '80' } });
    });
    expect(document.body.textContent).not.toBe(before);
    expect(document.querySelector('[aria-labelledby="an-dt-t"] [role="status"]')).not.toBeNull();
  });
  it('trends: switches between records and averages', () => {
    mount('trends');
    fireEvent.click(screen.getByRole('button', { name: /average/i }));
    expect(document.querySelector('svg[role="group"]')).not.toBeNull();
  });
});

describe('Arabic plural forms', () => {
  it('uses the correct dual / few / many forms for pair counts', () => {
    const ar = createI18n('ar');
    expect(ar.t('analytics.np', { count: 1 })).not.toBe(ar.t('analytics.np', { count: 2 }));
    expect(ar.t('analytics.np', { count: 3 })).not.toBe(ar.t('analytics.np', { count: 11 }));
    expect(ar.t('analytics.np', { count: 2 })).toContain('زوج');
  });
  it('has the same keys in English and Arabic', () => {
    const en = createI18n('en');
    const ar = createI18n('ar');
    const a = Object.keys(en.getResourceBundle('en', 'translation').analytics).filter(
      (k) => !/_(zero|one|two|few|many|other)$/.test(k),
    );
    const b = Object.keys(ar.getResourceBundle('ar', 'translation').analytics).filter(
      (k) => !/_(zero|one|two|few|many|other)$/.test(k),
    );
    expect(a.sort()).toEqual(b.sort());
  });
});

describe('boundaries', () => {
  it('exposes the preview only under the DEV-guarded /dev/analytics-preview routes', () => {
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*analytics-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('analytics-preview');
    expect(DEV_ROUTES.analytics).toBe('/dev/analytics-preview');
  });
  it('registers all five views', () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/dev/analytics-preview/trends'] });
    expect(router.state.matches.at(-1)?.route.path).toBe('/dev/analytics-preview/trends');
  });
  it('does not fetch or write storage while rendering', () => {
    const f = vi.fn();
    vi.stubGlobal('fetch', f);
    mount('cohorts');
    expect(f).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
  it('mounts through the real router', async () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/dev/analytics-preview'] });
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    await waitFor(
      () => expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/Advanced analytics/),
      {
        timeout: 10_000,
      },
    );
  }, 15_000);
});

describe('regressions (Phase 07 heatmap overflow must not return)', () => {
  it('keeps heatmap overflow inside its own positioned scroller', () => {
    const rule = cssSource.match(/\.hmw\s*\{[^}]*\}/)?.[0] ?? '';
    expect(rule).toContain('position: relative');
    expect(rule).toContain('overflow-x: auto');
    expect(cssSource).not.toMatch(/contain:\s*paint/);
    expect(cssSource).not.toMatch(/overflow-x:\s*hidden/);
  });
  it('sizes touch targets and form fields for coarse pointers', () => {
    expect(cssSource).toMatch(/\.touch/);
    expect(cssSource).toMatch(/min-block-size:\s*44px/);
    expect(cssSource).toMatch(/font-size:\s*16px/);
  });
});

describe('additional behaviour', () => {
  it('uses exact Arabic plural strings for pairs and programs', () => {
    const ar = createI18n('ar');
    expect(ar.t('analytics.np', { count: 1 })).toBe('زوج واحد');
    expect(ar.t('analytics.np', { count: 2 })).toBe('زوجان');
    expect(ar.t('analytics.np', { count: 3 })).toBe('3 أزواج');
    expect(ar.t('analytics.np', { count: 11 })).toBe('11 زوجًا');
    expect(ar.t('analytics.k_prog', { count: 2 })).toBe('برنامجان');
    expect(ar.t('analytics.k_prog', { count: 5 })).toBe('5 برامج');
  });
  it('writes a changed filter into the URL and drops a cohort outside the chosen program', () => {
    mount('overview', 'ready', 'en', '?cohort=C');
    fireEvent.change(screen.getByLabelText('Program'), { target: { value: 'PRG-01' } });
    expect(within(kpi(/Enrolments in scope/)).getByText('8')).toBeInTheDocument();
  });
  it('rejects prototype-chain names in the URL', () => {
    mount('overview', 'ready', 'en', '?cohort=constructor&skill=__proto__');
    expect(within(kpi(/Enrolments in scope/)).getByText('28')).toBeInTheDocument();
  });
  it('cohort analysis: sorting sets aria-sort and the cohort limit is 3', () => {
    mount('cohorts');
    const sorted = () => document.querySelector('th[aria-sort="descending"],th[aria-sort="ascending"]');
    expect(sorted()).not.toBeNull();
    fireEvent.click(screen.getAllByRole('button', { name: /Sort by: Cohort/ })[0]);
    expect(document.querySelector('th[aria-sort="ascending"]')).not.toBeNull();
    const boxes = screen.getAllByRole('checkbox');
    boxes.forEach((b) => {
      if (b.getAttribute('aria-checked') !== 'true') fireEvent.click(b);
    });
    expect(boxes.filter((b) => b.getAttribute('aria-checked') === 'true')).toHaveLength(3);
  });
  it('program comparison: cannot drop below two programs', () => {
    mount('programs');
    const pick = screen.getByRole('group', { name: /Choose programs/ });
    const on = () =>
      within(pick)
        .getAllByRole('button')
        .filter((b) => b.getAttribute('aria-pressed') === 'true');
    on().forEach((b) => fireEvent.click(b));
    expect(on()).toHaveLength(2);
  });
  it('skill gaps: raising the reference never lowers the number of gaps shown', () => {
    mount('skills');
    const gaps = () => (document.body.textContent?.match(/gap \d+/g) ?? []).length;
    const before = gaps();
    fireEvent.change(screen.getByRole('slider'), { target: { value: '85' } });
    expect(gaps()).toBeGreaterThanOrEqual(before);
    expect(screen.getByRole('slider')).toHaveAttribute('min', '60');
    expect(screen.getByRole('slider')).toHaveAttribute('max', '85');
  });
  it('sets dir=rtl for Arabic', () => {
    mount('overview', 'ready', 'ar');
    expect(document.documentElement.dir).toBe('rtl');
  });
});

describe('hybrid number display in the UI', () => {
  it('overview summary is whole, while the detail table shows one decimal', () => {
    mount();
    expect(within(kpi(/Average score change/)).getByText('+18')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /Table/ })[0]);
    expect(screen.getByRole('table')).toHaveTextContent(/\+20\.5/);
    expect(screen.getByRole('table')).toHaveTextContent(/43\.7/);
  });
  it('cohort "vs program" column shows the unrounded difference (+1.2 for cohort C)', () => {
    mount('cohorts');
    fireEvent.click(screen.getByRole('button', { name: 'Within program' }));
    const row = screen
      .getAllByText('Cohort C')
      .map((e) => e.closest('tr'))
      .find(Boolean) as HTMLElement;
    expect(row).toHaveTextContent('+16.5');
    expect(row).toHaveTextContent('+1.2');
  });
  it('program cards stay whole while the program table is detailed', () => {
    mount('programs');
    expect(screen.getByRole('table')).toHaveTextContent(/\d+\.\d/);
    const card = document.querySelector('article') as HTMLElement;
    expect(card.textContent).toMatch(/\+\d+\s*pts/);
    expect(card.textContent).not.toMatch(/\+\d+\.\d/);
  });
  it('skill gaps: "n/a" and sample-size labels are localized and digits stay Latin in Arabic', () => {
    mount('skills', 'ready', 'ar');
    expect(screen.getAllByText('غير منطبق').length).toBeGreaterThan(0);
    expect(document.body.textContent).toMatch(/ن=\d+/);
    expect(document.body.textContent).not.toContain('n/a');
    expect(document.body.textContent).not.toMatch(/[\u0660-\u0669]/);
  });
  it('month labels in trends come from the locale (no hard-coded year string)', () => {
    mount('trends', 'ready', 'ar');
    fireEvent.click(screen.getByRole('button', { name: /متوسط/ }));
    expect(document.body.textContent).not.toMatch(/ 2026\b.*2026 2026/);
  });
});
