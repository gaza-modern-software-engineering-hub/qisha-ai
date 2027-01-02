// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync, readdirSync } from 'node:fs';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter, createMemoryRouter } from 'react-router';
import { DEV_ROUTES } from '../../app/devNavigation';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import ar from '../../locales/ar.json';
import en from '../../locales/en.json';
import { syntheticAdapter } from '../assessments/adapter';
import { SAMPLES } from './fixtures/samples';
import { defaultConfig, progressBands, sanitizeFilters, setType, validate } from './model';
import { RP_BASE, RP_VIEWS, rpPaths, viewFromPath } from './paths';
import { ReportsPage } from './ReportsPage';
import type { ReportConfig, ReportView, ReportsSim } from './types';

const data = syntheticAdapter.getDataset();
const css: string = readFileSync('src/features/reports/Reports.module.css', 'utf8');

function Wrap({ children }: { children: React.ReactNode }) {
  useDocumentLocale();
  return <>{children}</>;
}

let rootEl: HTMLElement;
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
  document.body.innerHTML = '';
  rootEl = document.createElement('div');
  rootEl.id = 'root';
  document.body.append(rootEl);
});

/** Stateful host so configuration changes made on screen are kept, like the preview route does. */
function Host({ view, sim, initial }: { view: ReportView; sim: ReportsSim; initial: ReportConfig }) {
  const [cfg, setCfg] = useState(initial);
  return (
    <ReportsPage
      data={data}
      view={view}
      cfg={cfg}
      setCfg={setCfg}
      sim={sim}
      onRetry={() => undefined}
      onSelectType={(id) => setCfg((c) => setType(c, id))}
      onOpenSample={() => undefined}
    />
  );
}

function mount(
  view: ReportView = 'overview',
  o: { sim?: ReportsSim; lng?: 'en' | 'ar'; cfg?: Partial<ReportConfig>; search?: string } = {},
) {
  const { sim = 'ready', lng = 'en', cfg = {}, search = '' } = o;
  return render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter initialEntries={[`${rpPaths[view]}${search}`]}>
        <Wrap>
          <Host view={view} sim={sim} initial={{ ...defaultConfig(lng), ...cfg }} />
        </Wrap>
      </MemoryRouter>
    </I18nextProvider>,
    { container: rootEl },
  );
}

describe('Overview', () => {
  it('derives its key figures from the dataset', () => {
    mount();
    const items = within(screen.getAllByRole('list')[0])
      .getAllByRole('listitem')
      .map((x) => x.textContent ?? '');
    expect(items[0]).toContain('6'); // 6 of 7 report types available
    expect(items[1]).toContain(String(SAMPLES.length));
    expect(items[2]).toContain('24');
    expect(items[2]).toContain('28');
    expect(items[3]).toContain('50%');
    expect(items[3]).toContain('14');
  });

  it('shows the seven categories and keeps AI Insights Summary unavailable (nothing simulated)', () => {
    mount();
    const cats = within(screen.getByRole('region', { name: 'Report categories' }));
    expect(cats.getAllByRole('heading', { level: 3 })).toHaveLength(7);
    expect(cats.getByText('Unavailable')).toBeInTheDocument();
    expect(cats.getAllByRole('button', { pressed: false }).length).toBeGreaterThanOrEqual(5);
    expect(screen.getByText(/No approved AI or NLP outputs exist yet/)).toBeInTheDocument();
  });

  it('labels every sample as illustrative and never as a generated document', () => {
    mount();
    expect(screen.getAllByText('Illustrative sample')).toHaveLength(SAMPLES.length);
    expect(screen.getByText(/not real institutional reports/i)).toBeInTheDocument();
  });

  it('filters samples by type, status and text, and resets', async () => {
    const user = userEvent.setup();
    mount();
    await user.selectOptions(screen.getByLabelText('Report type'), 'training');
    expect(
      screen
        .getAllByRole('heading', { level: 3 })
        .filter((h) => /Training Program Report —/.test(h.textContent ?? '')),
    ).toHaveLength(2);
    await user.selectOptions(screen.getByLabelText('Report type'), 'all');
    await user.type(screen.getByLabelText('Search reports'), 'zzzz');
    expect(screen.getByText('No sample reports match')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'Reset filters' })[0]);
    expect(screen.queryByText('No sample reports match')).not.toBeInTheDocument();
  });

  it('switches between cards and an accessible table', async () => {
    const user = userEvent.setup();
    mount();
    await user.click(screen.getByRole('button', { name: 'Table' }));
    const table = screen.getByRole('table', { name: /Recently prepared/ });
    expect(within(table).getAllByRole('row')).toHaveLength(SAMPLES.length + 1);
  });
});

describe('Configuration', () => {
  it('starts valid for the default program report and enables preview', () => {
    mount('config');
    screen
      .getAllByRole('button', { name: 'Preview report' })
      .forEach((b) => expect(b).not.toHaveAttribute('aria-disabled'));
  });

  it('marks the AI category unavailable and blocks the preview with a reason', async () => {
    const user = userEvent.setup();
    mount('config');
    await user.click(screen.getByRole('radio', { name: /AI Insights Summary/ }));
    const btn = screen.getAllByRole('button', { name: 'Preview report' })[0];
    expect(btn).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getAllByText('This report type is unavailable').length).toBeGreaterThan(0);
    await user.click(btn);
    expect(screen.getAllByRole('alert').length).toBeGreaterThan(0);
  });

  it('requires a title and both custom dates, with errors tied to the fields', async () => {
    const user = userEvent.setup();
    mount('config');
    await user.type(screen.getByLabelText(/Report title/), 'x');
    await user.clear(screen.getByLabelText(/Report title/));
    // An emptied title falls back to the generated default; whitespace-only is rejected.
    await user.type(screen.getByLabelText(/Report title/), '   ');
    expect(screen.getByText('Enter a report title.')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Reporting period/), 'custom');
    expect(screen.getByText('Enter both dates, with the start on or before the end.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-10-01' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-09-01' } });
    expect(screen.getByText('Enter both dates, with the start on or before the end.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-11-01' } });
    expect(
      screen.queryByText('Enter both dates, with the start on or before the end.'),
    ).not.toBeInTheDocument();
  });

  it('focuses the first problem when preview is attempted while invalid', async () => {
    const user = userEvent.setup();
    mount('config', { cfg: { programId: 'all' } });
    await user.click(screen.getAllByRole('button', { name: 'Preview report' })[0]);
    expect(document.getElementById('rp-prog')).toHaveFocus();
  });

  it('keeps the cohort list to the chosen program and clears an impossible cohort', async () => {
    const user = userEvent.setup();
    mount('config', { cfg: { programId: 'PRG-02', cohort: 'D' } });
    const coh = () => document.getElementById('rp-coh') as HTMLSelectElement;
    expect(coh()).toHaveValue('D');
    await user.selectOptions(document.getElementById('rp-prog') as HTMLSelectElement, 'PRG-01');
    expect(coh()).toHaveValue('all');
  });

  it('shows the data coverage with denominators and missing-data warnings', () => {
    mount('config');
    const cov = within(screen.getByRole('complementary', { name: 'Data coverage for this scope' }));
    expect(cov.getByText(/have no post-assessment in range/)).toBeInTheDocument();
    expect(cov.getByText('Complete pairs').closest('div')?.textContent).toContain('3');
  });

  it('locks required sections and keeps a selection per report type', async () => {
    const user = userEvent.setup();
    mount('config');
    expect(screen.getByRole('checkbox', { name: /Data limitations and method/ })).toBeDisabled();
    await user.click(screen.getByRole('checkbox', { name: /Executive summary/ }));
    expect(screen.getByRole('checkbox', { name: /Executive summary/ })).not.toBeChecked();
    await user.click(screen.getByRole('radio', { name: /Cohort Performance Report/ }));
    expect(screen.getByRole('checkbox', { name: /Executive summary/ })).toBeChecked();
    await user.click(screen.getByRole('radio', { name: /Training Program Report/ }));
    expect(screen.getByRole('checkbox', { name: /Executive summary/ })).not.toBeChecked();
  });

  it('offers aggregate (default) and pseudonymous detail; named participants stay unavailable', () => {
    mount('config');
    expect(screen.getByRole('radio', { name: /Aggregate only/ })).toBeChecked();
    expect(screen.getByRole('radio', { name: /Pseudonymous references/ })).not.toBeChecked();
    expect(screen.getByRole('radio', { name: /Named participants/ })).toBeDisabled();
  });

  it('resets through a dialog that traps focus, closes on Escape and returns focus', async () => {
    const user = userEvent.setup();
    mount('config', { cfg: { title: 'Custom title' } });
    const opener = screen.getAllByRole('button', { name: 'Reset to defaults' })[0];
    opener.focus();
    await user.click(opener);
    const dlg = screen.getByRole('dialog', { name: 'Reset the configuration?' });
    expect(dlg).toBeInTheDocument();
    expect(rootEl).toHaveAttribute('inert');
    await user.keyboard('{Tab}{Tab}{Tab}');
    expect(dlg.contains(document.activeElement)).toBe(true);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(rootEl).not.toHaveAttribute('inert');
    expect(opener).toHaveFocus();
    expect((screen.getByLabelText(/Report title/) as HTMLInputElement).value).toBe('Custom title');
    await user.click(opener);
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    expect((screen.getByLabelText(/Report title/) as HTMLInputElement).value).toBe('');
  });
});

describe('Report screens', () => {
  it('renders each selected section with a table alternative where one exists', async () => {
    const user = userEvent.setup();
    mount('training');
    for (const name of [
      'Executive summary',
      'Enrolment summary',
      'Training progress and completion',
      'Assessment coverage',
      'Pre and post comparison (paired)',
      'Cohort breakdown',
      'Data limitations and method',
      'Data sources',
    ])
      expect(screen.getByRole('heading', { level: 2, name })).toBeInTheDocument();
    const card = screen.getByRole('region', { name: 'Training progress and completion' });
    await user.click(within(card).getByRole('button', { name: 'Table' }));
    expect(within(card).getByRole('table')).toBeInTheDocument();
  });

  it('states the data-integrity rules: no causal claim, missing is not zero, 3-pair threshold is illustrative', () => {
    mount('training');
    expect(screen.getAllByText(/do not show that training caused any change/).length).toBeGreaterThan(0);
    expect(screen.getByText(/never treated as zero/)).toBeInTheDocument();
    expect(screen.getByText(/illustrative, not institutional policy/)).toBeInTheDocument();
  });

  it('keeps participants out of the report by default (aggregate) and lists only pseudonymous references when chosen', () => {
    mount('skills', { cfg: { type: 'progress', programId: 'all' } });
    expect(screen.getByText('Participant-level rows are hidden (aggregate only).')).toBeInTheDocument();
    expect(screen.queryByText('P-1001')).not.toBeInTheDocument();
  });

  it('lists one row per participant reference with pseudonymous detail', () => {
    mount('skills', { cfg: { type: 'progress', programId: 'all', participantDetail: 'pseudonymous' } });
    const table = screen.getByRole('table', { name: /Participants in scope/ });
    expect(within(table).getAllByRole('row')).toHaveLength(24 + 1);
    const refs = within(table)
      .getAllByRole('rowheader')
      .map((c) => c.textContent);
    expect(refs.every((r) => /^P-\d{4}$/.test(r ?? ''))).toBe(true);
  });

  it('shows missing evidence as "Not recorded" and never as 0 in the skill-gap view', async () => {
    const user = userEvent.setup();
    mount('skills', { cfg: { type: 'skillgap', programId: 'PRG-04' } });
    const card = screen.getByRole('region', { name: 'Skill gap view' });
    await user.click(within(card).getByRole('button', { name: 'Table' }));
    expect(within(card).getAllByText('Not recorded').length).toBeGreaterThan(0);
  });

  it('withholds paired figures below three pairs', () => {
    mount('training', { cfg: { programId: 'PRG-01' } });
    expect(screen.getAllByText(/Not reported: fewer than 3 complete pairs/).length).toBeGreaterThan(0);
  });

  it('changes the gap view only through the illustrative reference level and basis', async () => {
    const user = userEvent.setup();
    mount('skills', { cfg: { type: 'skillgap', programId: 'all' } });
    const slider = screen.getByLabelText('Illustrative reference level');
    expect(slider).toHaveValue('70');
    fireEvent.change(slider, { target: { value: '85' } });
    expect(slider).toHaveValue('85');
    await user.click(screen.getByRole('button', { name: 'All pre scores (not paired)' }));
    expect(screen.getByRole('button', { name: 'All pre scores (not paired)' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('explains why the scope is empty instead of showing zeros', () => {
    mount('training', {
      cfg: { programId: 'PRG-01', period: { preset: 'custom', from: '2020-01-01', to: '2020-02-01' } },
    });
    // Enrolments still exist; every assessment is outside the range, so nothing is paired and values stay missing.
    expect(screen.queryByText(/NaN/)).not.toBeInTheDocument();
  });

  it('links to the configuration and the document', () => {
    mount('institution', { cfg: { type: 'institution', programId: 'all' } });
    expect(screen.getByRole('link', { name: 'Edit configuration' })).toHaveAttribute('href', rpPaths.config);
    expect(screen.getByRole('link', { name: 'Open document preview' })).toHaveAttribute(
      'href',
      rpPaths.document,
    );
  });
});

describe('Document preview', () => {
  it('disables PDF export and print with an explanation and generates nothing', async () => {
    const user = userEvent.setup();
    const create = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: create });
    mount('document');
    for (const name of ['Export PDF', 'Print']) {
      const b = screen.getByRole('button', { name });
      expect(b).toHaveAttribute('aria-disabled', 'true');
      await user.click(b);
    }
    expect(screen.getByText(/PDF export and printing are not available/)).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it('uses placeholders instead of invented institution, reference or date', () => {
    mount('document');
    const page = screen.getByRole('article');
    expect(page).toHaveTextContent('[Institution name]');
    expect(page).toHaveTextContent('[reference number]');
    expect(page).toHaveTextContent('[date placeholder]');
  });

  it('defaults to Fit Width and supports manual zoom and presets', async () => {
    const user = userEvent.setup();
    mount('document');
    expect(screen.getByRole('button', { name: 'Fit width' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: '60%' }));
    expect(screen.getByRole('button', { name: '60%' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('Zoom 60%')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Zoom in' }));
    expect(screen.getByText('Zoom 70%')).toBeInTheDocument();
    for (let i = 0; i < 10; i++) await user.click(screen.getByRole('button', { name: 'Zoom out' }));
    expect(screen.getByText('Zoom 30%')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Zoom out' })).toHaveAttribute('aria-disabled', 'true');
  });

  it('keeps the report language independent of the interface language', () => {
    mount('document', { lng: 'en', cfg: { language: 'ar' } });
    const stage = screen.getByRole('region', { name: 'The page below is the report document' });
    expect(stage).toHaveAttribute('lang', 'ar');
    expect(stage).toHaveAttribute('dir', 'rtl');
    expect(screen.getByRole('article')).toHaveTextContent('الملخص التنفيذي');
    // Controls stay in the interface language.
    expect(screen.getByRole('button', { name: 'Export PDF' })).toBeInTheDocument();
  });

  it('has no Safari-only or print/export code path', () => {
    expect(css).not.toMatch(/@media print/);
  });
});

describe('simulated states', () => {
  const cases: [ReportsSim, ReportView, RegExp][] = [
    ['loading', 'training', /./],
    ['empty', 'overview', /No reports configured yet/],
    ['error', 'training', /Reports could not be loaded/],
    ['error', 'document', /The preview could not be prepared/],
    ['noresults', 'overview', /No sample reports match/],
    ['insufficient', 'training', /Not reported: fewer than 3 complete pairs/],
    ['partial', 'training', /Partial data in this scope/],
    ['restricted', 'skills', /Restricted \(illustrative\)/],
  ];
  it.each(cases)('%s on %s', (sim, view, text) => {
    mount(view, { sim, cfg: view === 'skills' ? { type: 'progress', programId: 'all' } : {} });
    if (sim === 'loading')
      expect(screen.getByRole('status', { name: 'Loading reports' })).toHaveAttribute('aria-busy', 'true');
    else expect(screen.getAllByText(text).length).toBeGreaterThan(0);
  });

  it('restricted state withholds participant rows even when pseudonymous detail is chosen', () => {
    mount('skills', {
      sim: 'restricted',
      cfg: { type: 'progress', programId: 'all', participantDetail: 'pseudonymous' },
    });
    expect(screen.queryByRole('table', { name: /Participants in scope/ })).not.toBeInTheDocument();
  });

  it('reports an invalid sample reference without replacing the configuration', () => {
    const { container } = render(
      <I18nextProvider i18n={createI18n('en')}>
        <MemoryRouter>
          <Wrap>
            <ReportsPage
              data={data}
              view="config"
              cfg={defaultConfig('en')}
              setCfg={() => undefined}
              sim="ready"
              onRetry={() => undefined}
              onSelectType={() => undefined}
              onOpenSample={() => undefined}
              invalidRef="S-99"
            />
          </Wrap>
        </MemoryRouter>
      </I18nextProvider>,
      { container: rootEl },
    );
    expect(within(container).getByText('This report reference does not exist')).toBeInTheDocument();
    expect(within(container).getByText(/S-99/)).toBeInTheDocument();
  });
});

describe('section links', () => {
  it('names all six views and marks the current one', () => {
    mount('config');
    const nav = screen.getByRole('navigation', { name: 'Report sections' });
    expect(within(nav).getAllByRole('link')).toHaveLength(6);
    expect(within(nav).getByRole('link', { current: 'page' })).toHaveTextContent('Configure');
  });
  it('moves between links with the arrow keys following the reading direction', async () => {
    const user = userEvent.setup();
    mount('overview', { lng: 'ar' });
    const nav = screen.getByRole('navigation', { name: 'أقسام التقارير' });
    const links = within(nav).getAllByRole('link');
    links[0].focus();
    await user.keyboard('{ArrowLeft}');
    expect(links[1]).toHaveFocus();
    await user.keyboard('{End}');
    expect(links[5]).toHaveFocus();
  });
  it('maps every path to its view', () => {
    RP_VIEWS.forEach((v) => expect(viewFromPath(rpPaths[v])).toBe(v));
    expect(viewFromPath(`${RP_BASE}/`)).toBe('overview');
  });
});

describe('Arabic RTL', () => {
  it('renders the overview in Arabic with Latin digits and no English UI strings leaking', () => {
    mount('overview', { lng: 'ar' });
    expect(document.documentElement.getAttribute('dir')).toBe('rtl');
    expect(
      screen.getAllByRole('heading', { level: 3, name: /تقرير البرنامج التدريبي/ }).length,
    ).toBeGreaterThan(0);
    expect(rootEl.textContent).not.toMatch(/Report categories|Illustrative sample entries/);
  });
});

describe('localisation parity', () => {
  const a = (en as unknown as Record<string, Record<string, string>>).reports;
  const b = (ar as unknown as Record<string, Record<string, string>>).reports;
  it('has the same keys and placeholders in both languages', () => {
    const base = (k: string) => k.replace(/_(zero|one|two|few|many|other)$/, '');
    expect([...new Set(Object.keys(a).map(base))].sort()).toEqual(
      [...new Set(Object.keys(b).map(base))].sort(),
    );
    const ph = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort().join();
    // One/two/zero plural forms may legitimately omit the count (Arabic "زوجان").
    Object.keys(a)
      .filter((k) => k in b && !/_(zero|one|two)$/.test(k))
      .forEach((k) => expect(ph(b[k]), k).toBe(ph(a[k])));
  });
  it('defines every key the module uses', () => {
    const dir = 'src/features/reports';
    const files: string[] = readdirSync(dir).filter((f: string) => /\.tsx?$/.test(f) && !/\.test\./.test(f));
    const used = new Set<string>();
    files.forEach((f) => {
      const src: string = readFileSync(`${dir}/${f}`, 'utf8');
      for (const m of src.matchAll(/\bt\(\s*'([\w]+)'/g)) used.add(m[1]);
    });
    expect([...used].filter((k) => !(k in a) && !(`${k}_other` in a))).toEqual([]);
  });
  it('does not claim certification, accreditation or verified competency', () => {
    const text = Object.values(a).join(' ');
    expect(text).not.toMatch(/certified|accredited|verified competenc/i);
    expect(Object.values(b).join(' ')).not.toMatch(/موثّق|مُعتمد|مصدّق/);
  });
});

describe('DEV-only boundaries', () => {
  it('registers the routes only inside the DEV-guarded block', () => {
    ['', '/configure', '/training', '/skills', '/institution', '/document'].forEach((s) => {
      const router = createMemoryRouter(routes, { initialEntries: [`${RP_BASE}${s}`] });
      expect(router.state.matches.at(-1)?.route.path).toBe(`${RP_BASE}/*`);
    });
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*reports-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('reports-preview');
    expect(DEV_ROUTES.reports).toBe(RP_BASE);
  });
  it('is imported by the router only (no production module references it)', () => {
    const files: string[] = [];
    const walk = (d: string) =>
      readdirSync(d, { withFileTypes: true }).forEach((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? walk(`${d}/${e.name}`) : files.push(`${d}/${e.name}`),
      );
    walk('src');
    const users = files.filter(
      (f) =>
        /\.(ts|tsx)$/.test(f) &&
        !f.includes('.test.') &&
        !f.includes('src/features/reports/') &&
        /features\/reports|reports-preview/.test(readFileSync(f, 'utf8')),
    );
    expect(users.sort()).toEqual(['src/app/devNavigation.ts', 'src/app/routes.tsx']);
  });
  it('reaches into other features only through one shared seam', () => {
    const dir = 'src/features/reports';
    const files: string[] = readdirSync(dir).filter((f: string) => /\.tsx?$/.test(f) && !/\.test\./.test(f));
    const offenders = files.filter((f) => {
      if (f === 'shared.ts') return false;
      const src: string = readFileSync(`${dir}/${f}`, 'utf8');
      return /from '\.\.\/(training|analytics|assessments|skill-passport|dashboard|data-import|login|ai-insights)\/(ui|icons|charts|metrics|model|[\w/]*\.module\.css)'/.test(
        src,
      );
    });
    expect(offenders).toEqual([]);
  });
  it('has no backend call, export, persistence, AI assistant or random data', () => {
    const dir = 'src/features/reports';
    const src = (readdirSync(dir) as string[])
      .filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f))
      .map((f) => readFileSync(`${dir}/${f}`, 'utf8'))
      .join('\n');
    expect(src).not.toMatch(
      /fetch\(|XMLHttpRequest|axios|openai|chatbot|assistant|localStorage|sessionStorage/i,
    );
    expect(src).not.toMatch(/createObjectURL|window\.print|Math\.random|jspdf|html2canvas|download=/);
  });
});

describe('stylesheet contract', () => {
  it('pins the document paper to light tokens and keeps text at 12px or more', () => {
    expect(css).toMatch(/\.pg\s*\{[\s\S]*color-scheme: light/);
    expect(css).toMatch(/--color-surface: #ffffff/);
    const small = [...css.matchAll(/font-size:\s*(\d+(?:\.\d+)?)px/g)].filter((m) => Number(m[1]) < 12);
    expect(small).toEqual([]);
  });
  it('gives pointer targets of the document controls at least 44px', () => {
    expect(css).toMatch(/\.ib\s*\{[^}]*inline-size: 44px;[^}]*block-size: 44px/);
    expect(css).toMatch(/\.pre\s*\{[^}]*min-block-size: 44px/);
  });
  it("uses only the sibling modules' gradient kinds (active tab, edge fades, hatch, radio dot) and no animation", () => {
    const gradients = css.match(/linear-gradient\([^)]*\)|radial-gradient\([^)]*\)/g) ?? [];
    expect(gradients.length).toBeLessThanOrEqual(10);
    expect(css).not.toMatch(/@keyframes|animation:/);
  });
});

describe('review follow-ups', () => {
  it('pins every colour token the shared chart and table CSS reads inside the always-light paper', () => {
    const paper = css.slice(css.indexOf('.pg {'), css.indexOf('.meas {'));
    const shared = ['analytics/Analytics.module.css', 'training/Training.module.css']
      .map((f) => readFileSync(`src/features/${f}`, 'utf8'))
      .join('\n');
    const need = [
      '--color-text-soft',
      '--color-grad-a',
      '--color-grad-b',
      '--color-control-border',
      '--color-ok',
      '--color-er',
    ];
    need.forEach((n) => {
      expect(shared).toContain(`var(${n}`);
      expect(paper, n).toContain(`${n}:`);
    });
  });

  it('assigns fractional progress to exactly one band', () => {
    const es = [{ progress: 24.5 }, { progress: 25 }, { progress: 99.5 }, { progress: 100 }] as never;
    expect(progressBands(es).reduce((a, b) => a + b.count, 0)).toBe(4);
  });

  it('closes the reset dialog with Escape even when focus has fallen back to the page', async () => {
    const user = userEvent.setup();
    mount('config', { cfg: { title: 'Custom title' } });
    await user.click(screen.getAllByRole('button', { name: 'Reset to defaults' })[0]);
    (document.activeElement as HTMLElement).blur();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps the KPI strip consistent with the insufficient state', () => {
    mount('training', { sim: 'insufficient' });
    expect(screen.queryByText(/^\+\d+/)).not.toBeInTheDocument();
  });

  it('keeps focus on a zoom button that reaches its limit', async () => {
    const user = userEvent.setup();
    mount('document');
    await user.click(screen.getByRole('button', { name: '60%' }));
    const out = screen.getByRole('button', { name: 'Zoom out' });
    for (let i = 0; i < 3; i++) await user.click(out);
    expect(out).toHaveAttribute('aria-disabled', 'true');
    out.focus();
    await user.click(out);
    expect(out).toHaveFocus();
  });
});

describe('closure corrections', () => {
  it('drops unknown Overview URL filter values to "all" and shows every sample', () => {
    const raw = {
      q: 'x'.repeat(200),
      type: 'junk',
      programId: 'PRG-99',
      cohort: 'Z',
      period: 'h3',
      status: 'zz',
    };
    const { filters, invalid } = sanitizeFilters(data, raw);
    expect(filters).toMatchObject({
      type: 'all',
      programId: 'all',
      cohort: 'all',
      period: 'all',
      status: 'all',
    });
    expect(filters.q).toHaveLength(80);
    expect(invalid.sort()).toEqual(['cohort', 'period', 'programId', 'status', 'type']);
    expect(
      sanitizeFilters(data, {
        ...raw,
        type: 'training',
        programId: 'PRG-02',
        cohort: 'D',
        period: 'h2',
        status: 'rv',
      }).invalid,
    ).toEqual([]);
  });

  it('renders the Overview safely with junk filters in the URL and clears them on the next change', async () => {
    const user = userEvent.setup();
    mount('overview', { search: '?type=junk&prog=PRG-99&st=zz&per=h3' });
    expect(screen.getAllByText('Illustrative sample')).toHaveLength(SAMPLES.length);
    const type = screen.getByLabelText('Report type') as HTMLSelectElement;
    expect(type.value).toBe('all');
    await user.selectOptions(type, 'training');
    expect(screen.getAllByRole('heading', { level: 3 }).length).toBeGreaterThan(0);
  });

  it('gives AI Insights Summary one explanation and no section configuration', async () => {
    const user = userEvent.setup();
    mount('config');
    await user.click(screen.getByRole('radio', { name: /AI Insights Summary/ }));
    expect(validate(data, { ...defaultConfig('en'), type: 'ai' })).toEqual([
      { field: 'type', code: 'type_unavailable' },
    ]);
    expect(screen.getAllByText('This report type is unavailable')).toHaveLength(1);
    expect(screen.queryByText('Select at least one section.')).not.toBeInTheDocument();
    expect(screen.getByText(/Sections cannot be configured/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /Executive summary/ })).toBeNull();
    expect(screen.getAllByRole('button', { name: 'Preview report' })[0]).toHaveAttribute(
      'aria-disabled',
      'true',
    );
  });

  it('restores the previous document title when the module unmounts', () => {
    document.title = 'Before';
    const { unmount } = mount('overview');
    expect(document.title).not.toBe('Before');
    unmount();
    expect(document.title).toBe('Before');
  });

  it('does not generate, download, persist or request anything from a disabled action', async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.fn();
    const printSpy = vi.fn();
    const urlSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: urlSpy });
    window.print = printSpy;
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    mount('document');
    const before = setItem.mock.calls.length;
    for (const name of ['Export PDF', 'Print']) await user.click(screen.getByRole('button', { name }));
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(printSpy).not.toHaveBeenCalled();
    expect(urlSpy).not.toHaveBeenCalled();
    expect(setItem.mock.calls.length).toBe(before);
    expect(document.querySelector('a[download]')).toBeNull();
    vi.unstubAllGlobals();
    setItem.mockRestore();
  });

  it('wraps long unbroken titles on the paper instead of clipping them', () => {
    expect(css).toMatch(/\.dt\s*\{[^}]*overflow-wrap: anywhere/);
    mount('document', { cfg: { title: 'W'.repeat(180) } });
    expect(screen.getByRole('article')).toHaveTextContent('W'.repeat(180));
  });

  it('localises the sample-size label in Arabic (no Latin "n=" left in the gap view)', () => {
    mount('skills', { lng: 'ar', cfg: { type: 'skillgap', programId: 'all' } });
    expect(rootEl.textContent).not.toMatch(/\bn=/);
    expect(rootEl.textContent).toMatch(/ن=/);
  });

  it('stretches the shared select to its field so the chevron stays inside', () => {
    expect(css).toMatch(
      /\.root \[class\*='_qSel_'\] select[\s\S]*inline-size: 100%[\s\S]*max-inline-size: none/,
    );
  });
});
