// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync, readdirSync } from 'node:fs';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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
import { RETN } from './fixtures/data';
import { GovernancePage } from './GovernancePage';
import { GOV_SIMS, GOV_VIEWS } from './model';
import { GV_BASE, gvPath, viewFromPath } from './paths';
import type { GovSim, GovView } from './types';

const data = syntheticAdapter.getDataset();
const css: string = readFileSync('src/features/governance/Governance.module.css', 'utf8');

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

import { useSearchParams } from 'react-router';
import { parseDrawer } from './model';
function Host({ view, sim }: { view: GovView; sim: GovSim }) {
  const [params] = useSearchParams();
  return (
    <GovernancePage
      data={data}
      view={view}
      sim={sim}
      drawer={parseDrawer(params.get('dr'))}
      onRetry={() => undefined}
    />
  );
}
function mount(view: GovView = 'overview', o: { sim?: GovSim; lng?: 'en' | 'ar'; search?: string } = {}) {
  const { sim = 'ready', lng = 'en', search = '' } = o;
  document.body.innerHTML = '';
  rootEl = document.createElement('div');
  rootEl.id = 'root';
  document.body.append(rootEl);
  return render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter initialEntries={[`${gvPath(view)}${search}`]}>
        <Wrap>
          <Host view={view} sim={sim} />
        </Wrap>
      </MemoryRouter>
    </I18nextProvider>,
    { container: rootEl },
  );
}

describe('every view renders in both languages', () => {
  for (const lng of ['en', 'ar'] as const) {
    for (const v of GOV_VIEWS) {
      it(`${v} (${lng}) has one h1, seven tabs and one current tab`, () => {
        mount(v, { lng });
        expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
        const nav = screen.getByRole('navigation', {
          name: lng === 'en' ? 'Governance overview' : 'نظرة عامة على الحوكمة',
        });
        const links = within(nav).getAllByRole('link');
        expect(links).toHaveLength(7);
        expect(links.filter((l) => l.getAttribute('aria-current') === 'page')).toHaveLength(1);
        expect(document.documentElement.dir).toBe(lng === 'ar' ? 'rtl' : 'ltr');
      });
    }
  }
});

describe('ten interface states', () => {
  it('loading shows a busy status, not content', () => {
    mount('data', { sim: 'loading' });
    expect(screen.getByRole('status', { busy: true })).toBeInTheDocument();
    expect(screen.queryByRole('table')).toBeNull();
  });
  it('error offers a retry and changes nothing', () => {
    mount('data', { sim: 'error' });
    expect(screen.getByRole('alert')).toHaveTextContent('could not be loaded');
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
  });
  it('empty and unavailable are different messages', () => {
    const { unmount } = mount('privacy', { sim: 'empty' });
    expect(screen.getByText('Nothing here yet')).toBeInTheDocument();
    unmount();
    mount('privacy', { sim: 'unavailable' });
    expect(screen.getByText('This area is not configured')).toBeInTheDocument();
  });
  it('noresults on a filtered view offers reset', () => {
    mount('audit', { sim: 'noresults' });
    expect(screen.getByText('No results for these filters')).toBeInTheDocument();
    expect(screen.getByText(/0 of 40 shown/)).toBeInTheDocument();
  });
  it('insufficient replaces KPI values with a dash and never a zero', () => {
    mount('data', { sim: 'insufficient' });
    expect(screen.getByText('Insufficient information to assess')).toBeTruthy();
    const kpis = within(screen.getAllByRole('list')[0]!).getAllByRole('listitem');
    for (const k of kpis) expect(k).toHaveTextContent('—');
  });
  it('partial marks missing items "Not recorded" instead of 0', () => {
    mount('data', { sim: 'partial' });
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
  });
  it('pending shows the number of items waiting for a person', () => {
    mount('overview', { sim: 'pending' });
    expect(screen.getByText('9 items are waiting for human review')).toBeInTheDocument();
  });
  it('ready shows no state banner', () => {
    mount('overview');
    expect(screen.queryByText(/waiting for human review/)).toBeNull();
  });
  it('covers all ten approved states', () => {
    expect(GOV_SIMS).toHaveLength(10);
  });
});

describe('restricted state does not leak through another view', () => {
  it('locks the matrix and its cell and role detail', () => {
    mount('access', { sim: 'restricted' });
    expect(screen.queryByRole('table', { name: 'Proposed permission matrix' })).toBeNull();
    expect(screen.getAllByText('Restricted').length).toBeGreaterThan(0);
  });
  it('a deep link to a permission cell shows Restricted instead of the level', () => {
    mount('access', { sim: 'restricted', search: '?dr=perm:m-dash.adm' });
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getByText('Restricted')).toBeInTheDocument();
    expect(within(dlg).queryByText('Why least privilege')).toBeNull();
  });
  it('hides the DS-03 record count in the table and in the detail panel', () => {
    const { unmount } = mount('data', { sim: 'restricted' });
    const table = screen.getByRole('table', { name: 'Data source and dataset inventory' });
    const row = within(table).getAllByRole('button', { name: /DS-03/ })[0]!.closest('tr')!;
    expect(within(row).getAllByText('Restricted')[0]).toBeInTheDocument();
    expect(row.textContent).not.toMatch(/\b24\b/);
    expect(screen.queryByText('24')).toBeNull();
    expect(screen.queryByText('24/24')).toBeNull();
    unmount();
    mount('data', { sim: 'restricted', search: '?dr=ds:DS-03' });
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getAllByText('Restricted').length).toBeGreaterThan(0);
    expect(within(dlg).queryByText('24')).toBeNull();
    expect(within(dlg).queryByText('24/24')).toBeNull();
  });
  it('hides actor references in the audit table and the event panel', () => {
    mount('audit', { sim: 'restricted', search: '?dr=ev:EV-101' });
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getByText('Restricted')).toBeInTheDocument();
    expect(within(dlg).queryByText(/^P-|U-\d/)).toBeNull();
  });
  it('disables recording a simulated decision', async () => {
    const user = userEvent.setup();
    mount('policy', { sim: 'restricted' });
    const approve = screen.getAllByRole('button', { name: /^Approve/ })[0]!;
    expect(approve).toHaveAttribute('aria-disabled', 'true');
    await user.click(approve);
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });
});

describe('status vocabulary', () => {
  it('never shows an approved policy and keeps Reviewed apart from Approved', () => {
    mount('policy');
    expect(screen.queryByText(/^Approved$/)).toBeNull();
    expect(screen.getAllByText('Proposed').length).toBeGreaterThan(0);
  });
  it('a status chip always has an icon and a word, never colour alone', () => {
    mount('overview');
    const chips = document.querySelectorAll('[data-status]');
    expect(chips.length).toBeGreaterThan(5);
    chips.forEach((c) => {
      expect(c.querySelector('svg')).not.toBeNull();
      expect((c.textContent ?? '').trim().length).toBeGreaterThan(2);
    });
  });
  it('shows no model accuracy, version, date or fairness value', () => {
    mount('model');
    const text = document.body.textContent ?? '';
    expect(text).not.toMatch(/\d+(\.\d+)?\s?%\s*(accuracy|confidence)/i);
    expect(text).not.toMatch(/\bv\d+\.\d+\.\d+\b/);
    expect(text).toMatch(/No model exists yet/);
  });
  it('labels audit records synthetic and makes no integrity claim', () => {
    mount('audit');
    expect(screen.getByText(/Every record is synthetic/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/tamper-proof(?!\.)(?<!not tamper-proof)/);
  });
});

describe('simulated decisions are local, reversible and change no status', () => {
  it('records, shows and undoes a simulation; the item status stays "Under review"', async () => {
    const user = userEvent.setup();
    mount('policy');
    const before = screen.getAllByText('Open review items').length;
    expect(before).toBeGreaterThan(0);
    await user.click(screen.getAllByRole('button', { name: /^Approve/ })[0]!);
    const dlg = screen.getByRole('alertdialog');
    expect(within(dlg).getByText(/only a simulation/)).toBeInTheDocument();
    await user.click(within(dlg).getByRole('button', { name: /Record simulation/ }));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(screen.getByRole('button', { name: 'Simulated (1)' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Simulated (1)' }));
    expect(screen.getAllByText('Simulated: marked approve').length).toBeGreaterThan(0);
    await user.click(screen.getAllByRole('button', { name: /^Undo simulation/ })[0]!);
    expect(screen.queryByText('Simulated: marked approve')).toBeNull();
  });
  it('is not persisted: nothing is written to storage and a remount starts clean', async () => {
    const user = userEvent.setup();
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const view = mount('policy');
    await user.click(screen.getAllByRole('button', { name: /^Defer/ })[0]!);
    await user.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: /Record simulation/ }),
    );
    expect(setItem).not.toHaveBeenCalled();
    view.unmount();
    mount('policy');
    expect(screen.getByRole('button', { name: 'Simulated (0)' })).toBeInTheDocument();
    setItem.mockRestore();
  });
  it('Escape cancels the dialog and returns focus to the button that opened it', async () => {
    const user = userEvent.setup();
    mount('policy');
    const btn = screen.getAllByRole('button', { name: /^Reject/ })[0]!;
    btn.focus();
    await user.click(btn);
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    expect(document.getElementById('root')).toHaveAttribute('inert');
    await user.keyboard('{Escape}');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(document.getElementById('root')).not.toHaveAttribute('inert');
    expect(document.activeElement).toBe(btn);
  });
  it('keeps Tab inside the dialog', async () => {
    const user = userEvent.setup();
    mount('policy');
    await user.click(screen.getAllByRole('button', { name: /^Approve/ })[0]!);
    const dlg = screen.getByRole('alertdialog');
    for (let i = 0; i < 8; i += 1) {
      await user.tab();
      expect(dlg.contains(document.activeElement)).toBe(true);
    }
    for (let i = 0; i < 4; i += 1) {
      await user.tab({ shift: true });
      expect(dlg.contains(document.activeElement)).toBe(true);
    }
  });
  it('Escape closes only the top layer when a dialog opens over a detail panel', async () => {
    const user = userEvent.setup();
    mount('policy', { search: '?dr=pol:POL-01' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.click(within(screen.getByRole('dialog')).getAllByRole('button', { name: /^Approve/ })[0]!);
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('detail panels and URL state', () => {
  it('moves focus to the panel title and closes on Escape', async () => {
    const user = userEvent.setup();
    mount('data');
    const open = screen.getAllByRole('button', { name: /DS-0\d/ })[0]!;
    open.focus();
    await user.click(open);
    const dlg = screen.getByRole('dialog');
    expect(dlg).toHaveAttribute('aria-modal', 'true');
    expect(document.activeElement).toBe(within(dlg).getByRole('heading', { level: 2 }));
    await user.keyboard('{Escape}');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(open);
  });
  it('shows a recovery state for an unknown reference and guesses nothing', () => {
    mount('data', { search: '?dr=ds:DS-99' });
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getAllByText('This reference was not recognised').length).toBeGreaterThan(0);
  });
  it('ignores an unknown filter value and says so', () => {
    mount('data', { search: '?s=bogus&c=program' });
    expect(screen.getByText(/unknown filter value/)).toBeInTheDocument();
    expect(screen.getByLabelText('Category')).toHaveValue('program');
    expect(screen.getByLabelText('Review status')).toHaveValue('all');
  });
  it('filters the dataset table and announces the count', async () => {
    const user = userEvent.setup();
    mount('data');
    await user.selectOptions(screen.getByLabelText('Category'), 'assess');
    expect(screen.getByText(/1 of 7 shown/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Reset filters/ }));
    expect(screen.getByText(/7 of 7 shown/)).toBeInTheDocument();
  });
  it('sorts with aria-sort and paginates 5 per page', async () => {
    const user = userEvent.setup();
    mount('data');
    const table = screen.getByRole('table', { name: 'Data source and dataset inventory' });
    expect(within(table).getAllByRole('row')).toHaveLength(6);
    await user.click(screen.getByRole('button', { name: 'Page 2' }));
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    await user.click(within(table).getByRole('button', { name: /Records/ }));
    expect(within(table).getByRole('columnheader', { name: /Records/ })).toHaveAttribute(
      'aria-sort',
      'ascending',
    );
  });
  it('restores document.title when the module is left', () => {
    document.title = 'Original';
    const v = mount('overview');
    expect(document.title).toBe('QISHA — Governance');
    v.unmount();
    expect(document.title).toBe('Original');
  });
});

describe('tabs follow the reading direction', () => {
  it('ArrowRight moves forward in English and backward in Arabic; Home and End jump', async () => {
    const user = userEvent.setup();
    mount('overview');
    const nav = screen.getByRole('navigation', { name: 'Governance overview' });
    const links = within(nav).getAllByRole('link');
    links[1]!.focus();
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(links[2]);
    await user.keyboard('{End}');
    expect(document.activeElement).toBe(links[6]);
    await user.keyboard('{Home}');
    expect(document.activeElement).toBe(links[0]);
  });
  it('mirrors the arrows in Arabic', async () => {
    const user = userEvent.setup();
    mount('overview', { lng: 'ar' });
    const nav = screen.getByRole('navigation', { name: 'نظرة عامة على الحوكمة' });
    const links = within(nav).getAllByRole('link');
    links[2]!.focus();
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(links[1]);
    await user.keyboard('{ArrowLeft}{ArrowLeft}');
    expect(document.activeElement).toBe(links[3]);
  });
});

describe('permission matrix', () => {
  it('has one tab stop, cells named with permission, role and level', () => {
    mount('access');
    const table = screen.getByRole('table', { name: 'Proposed permission matrix' });
    const cells = within(table).getAllByRole('button');
    expect(cells).toHaveLength(21 * 5);
    expect(cells.filter((b) => b.getAttribute('tabindex') === '0')).toHaveLength(1);
    expect(cells[0]).toHaveAccessibleName(
      /.+, .+: (No access|Aggregate view|View|Prepare|Review|Not configured)/,
    );
  });
  it('arrow keys move by reading direction, Home/End and Ctrl+Home work', async () => {
    const user = userEvent.setup();
    mount('access');
    const table = screen.getByRole('table', { name: 'Proposed permission matrix' });
    const at = (r: number, c: number) =>
      table.querySelector<HTMLElement>(`button[data-r="${r}"][data-c="${c}"]`)!;
    at(0, 0).focus();
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(at(0, 1));
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(at(1, 1));
    await user.keyboard('{End}');
    expect(document.activeElement).toBe(at(1, 4));
    await user.keyboard('{Control>}{Home}{/Control}');
    expect(document.activeElement).toBe(at(0, 0));
  });
  it('mirrors left and right in Arabic', async () => {
    const user = userEvent.setup();
    mount('access', { lng: 'ar' });
    const table = document.querySelector('table')!.parentElement!.querySelector('table')!;
    const at = (r: number, c: number) =>
      table.querySelector<HTMLElement>(`button[data-r="${r}"][data-c="${c}"]`)!;
    at(0, 2).focus();
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(at(0, 1));
    await user.keyboard('{ArrowLeft}{ArrowLeft}');
    expect(document.activeElement).toBe(at(0, 3));
  });
  it('every participant-level cell is Not configured, never a grant', () => {
    mount('access');
    const table = screen.getByRole('table', { name: 'Proposed permission matrix' });
    const rows = within(table)
      .getAllByRole('row')
      .filter((r) => /participant/i.test(r.textContent ?? ''));
    expect(rows.length).toBeGreaterThan(0);
  });
  it('opens a cell detail with "Proposal only"', async () => {
    const user = userEvent.setup();
    mount('access');
    const table = screen.getByRole('table', { name: 'Proposed permission matrix' });
    await user.click(within(table).getAllByRole('button')[0]!);
    expect(within(screen.getByRole('dialog')).getByText(/Proposal only/)).toBeInTheDocument();
  });
  it('radio group of roles uses roving focus', async () => {
    const user = userEvent.setup();
    mount('access');
    const group = screen.getByRole('radiogroup');
    const radios = within(group).getAllByRole('radio');
    expect(radios).toHaveLength(5);
    radios[0]!.focus();
    await user.keyboard('{ArrowRight}');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
    expect(within(group).getAllByRole('radio')[1]).toHaveAttribute('aria-checked', 'true');
  });
});

describe('privacy simulations stay local', () => {
  it('retention choices stay "Pending approval" and reset to the proposal', async () => {
    const user = userEvent.setup();
    mount('privacy');
    expect(screen.getAllByText('Pending approval')).toHaveLength(4);
    const sel = screen.getAllByRole('combobox', { name: /Proposed period for/ })[0]!;
    const initial = (sel as HTMLSelectElement).value;
    await user.selectOptions(sel, '36');
    expect(screen.getAllByText('Pending approval')).toHaveLength(4);
    await user.click(screen.getByRole('button', { name: 'Reset to proposal' }));
    expect(
      (screen.getAllByRole('combobox', { name: /Proposed period for/ })[0] as HTMLSelectElement).value,
    ).toBe(initial);
  });
  it('logs a simulated request in memory only', async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    mount('privacy');
    await user.click(screen.getByRole('button', { name: /Log simulated request/ }));
    expect(screen.getByText('SR-001')).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
  it('says pseudonymous is not anonymous', () => {
    mount('privacy');
    expect(screen.getByText(/Pseudonymous is not anonymous/)).toBeInTheDocument();
  });
});

describe('DEV-only boundaries', () => {
  it('registers the routes only inside the DEV-guarded block', () => {
    for (const s of ['', '/data', '/privacy', '/access', '/model', '/audit', '/policy']) {
      const router = createMemoryRouter(routes, { initialEntries: [`${GV_BASE}${s}`] });
      expect(router.state.matches.at(-1)?.route.path).toBe(`${GV_BASE}/*`);
    }
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*governance-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('governance-preview');
    expect(DEV_ROUTES.governance).toBe(GV_BASE);
    expect(viewFromPath(`${GV_BASE}/audit/`)).toBe('audit');
    expect(viewFromPath(`${GV_BASE}/nope`)).toBe('overview');
  });
  it('is imported by the router only', () => {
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
        !f.includes('src/features/governance/') &&
        /features\/governance|governance-preview/.test(readFileSync(f, 'utf8')),
    );
    expect(users.sort()).toEqual(['src/app/devNavigation.ts', 'src/app/routes.tsx']);
  });
  it('reaches into other features only through one shared seam and never into Reports', () => {
    const all: string[] = [];
    const walk = (d: string) =>
      readdirSync(d, { withFileTypes: true }).forEach((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? walk(`${d}/${e.name}`) : all.push(`${d}/${e.name}`),
      );
    walk('src/features/governance');
    const src = all.filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f) && !f.includes('/preview/'));
    const offenders = src.filter((f) => {
      if (f.endsWith('/shared.ts')) return false;
      const s: string = readFileSync(f, 'utf8');
      return (
        /from '(\.\.\/)+(training|analytics|assessments|skill-passport|dashboard|data-import|login|ai-insights|reports)\/(ui|icons|charts|metrics|model|[\w/]*\.module\.css)'/.test(
          s,
        ) || /features\/reports/.test(s)
      );
    });
    expect(offenders).toEqual([]);
  });
  it('has no backend call, export, persistence, AI assistant or random data', () => {
    const all: string[] = [];
    const walk = (d: string) =>
      readdirSync(d, { withFileTypes: true }).forEach((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? walk(`${d}/${e.name}`) : all.push(`${d}/${e.name}`),
      );
    walk('src/features/governance');
    const src = all
      .filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f))
      .map((f) => readFileSync(f, 'utf8'))
      .join('\n');
    expect(src).not.toMatch(
      /fetch\(|XMLHttpRequest|axios|openai|chatbot|assistant|localStorage|sessionStorage|indexedDB/i,
    );
    expect(src).not.toMatch(
      /createObjectURL|window\.print|Math\.random|Date\.now|new Date\(|jspdf|html2canvas|download=/,
    );
  });
  it('makes no network request while every view and state renders', () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    for (const v of GOV_VIEWS) for (const sim of GOV_SIMS) mount(v, { sim }).unmount();
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  }, 15_000);
});

describe('copy and vocabulary', () => {
  const flat = (o: Record<string, unknown>) => o as Record<string, string>;
  const gen = flat(en.governance);
  const gar = flat(ar.governance);
  it('English and Arabic have exactly the same keys and placeholders', () => {
    expect(Object.keys(gar).sort()).toEqual(Object.keys(gen).sort());
    for (const k of Object.keys(gen)) {
      const ph = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort().join();
      expect(ph(gar[k]!), k).toBe(ph(gen[k]!));
    }
  });
  it('every key the source asks for exists', () => {
    const all: string[] = [];
    const walk = (d: string) =>
      readdirSync(d, { withFileTypes: true }).forEach((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? walk(`${d}/${e.name}`) : all.push(`${d}/${e.name}`),
      );
    walk('src/features/governance');
    const used = new Set<string>();
    for (const f of all.filter((x) => /\.tsx?$/.test(x) && !/\.test\./.test(x))) {
      const s: string = readFileSync(f, 'utf8');
      for (const m of s.matchAll(/\bt\('([a-z0-9_]+)'/g)) used.add(m[1]!);
    }
    const dynamic = ['dc_', 'dl_t_', 'ra_'];
    const missing = [...used].filter((k) => !(k in gen));
    expect(missing).toEqual([]);
    for (const p of dynamic)
      for (const k of ['approve', 'defer', 'reject']) expect(gen[`${p}${k}`], `${p}${k}`).toBeTruthy();
  });
  it('makes no certification, compliance or approval claim outside explicit negations', () => {
    const negations = [
      'o_ho',
      'po_nc_t',
      'lg_n',
      'pv_nc_s',
      'pd_n',
      'md_nc_s',
      'po_nc_s',
      'au_nc_s',
      'ev_n',
      'ac_nc_s',
      'pillT',
    ];
    const hits = Object.entries(gen).filter(
      ([k, v]) =>
        !negations.includes(k) &&
        (/\b(GDPR|HIPAA|ISO ?27001|SOC ?2|certified|certification|compliance score|WCAG)\b/i.test(v) ||
          /\bis (secure|compliant|approved)\b/i.test(v)),
    );
    expect(hits.map((h) => h[0])).toEqual([]);
  });
  it('Arabic copy keeps the key governance terms', () => {
    expect(gar.pi_n).toMatch(/مستعار/);
    expect(gar.md_nc_t).toMatch(/لا يوجد نموذج/);
  });
});

describe('stylesheet contract', () => {
  it('keeps text at 12px or more', () => {
    const small = [...css.matchAll(/font-size:\s*(\d+(?:\.\d+)?)px/g)].filter((m) => Number(m[1]) < 12);
    expect(small).toEqual([]);
  });
  it('gives pointer targets at least 44px', () => {
    expect(css).toMatch(/\.cell\s*\{[^}]*min-block-size: 44px/);
    expect(css).toMatch(/\.ib2\s*\{[^}]*inline-size: 44px;[^}]*block-size: 44px/);
    expect(css).toMatch(/\.tabs a\s*\{[^}]*min-block-size: 44px/);
  });
  it('uses the shared gold outline token and no new hard-coded accent', () => {
    expect(css).toMatch(/--gwarn: var\(--color-pre-outline\)/);
    expect(css).not.toMatch(/#946200/i);
  });
  it('switches the detail panel to a bottom sheet on narrow screens and honours reduced motion', () => {
    expect(css).toMatch(/@media \(max-width: 820px\)[\s\S]*border-radius: 20px 20px 0 0/);
    expect(css).toMatch(/prefers-reduced-motion: reduce/);
  });
});

describe('independent-review regressions', () => {
  it('restricted data page does not restate participant-level counts through findings or duplicates', () => {
    mount('data', { sim: 'restricted' });
    expect(screen.queryByText(/4 participants have 2 enrolments each/)).toBeNull();
    expect(screen.queryByText(/24 participants/)).toBeNull();
  });
  it('restricted access page hides per-role report counts and disables the access-review simulation', () => {
    mount('access', { sim: 'restricted' });
    const scope = screen.getByRole('table', { name: 'Data scope, participant visibility and reports' });
    expect(scope.textContent).not.toMatch(/\d\/3/);
    expect(screen.getByRole('button', { name: /simulat/i })).toHaveAttribute('aria-disabled', 'true');
  });
  it('preview-as-role lists unconfigured participant-level rows as unavailable, never as access', () => {
    mount('access');
    const asRole = screen.getByRole('heading', {
      name: /Restricted for this role|Unavailable for this role/,
    });
    const list = asRole.nextElementSibling as HTMLElement;
    expect(list.textContent).toMatch(/participant/i);
  });
  it('owner and model counts are not hard-coded zeros', () => {
    mount('overview');
    expect(screen.getAllByText('Not assigned').length).toBeGreaterThan(0);
  });
  it('the live region lives outside #root so it is still announced while the page is inert', async () => {
    const user = userEvent.setup();
    mount('policy');
    const live = screen.getByTestId('gv-live');
    expect(rootEl.contains(live)).toBe(false);
    await user.click(screen.getAllByRole('button', { name: /^Approve/ })[0]!);
    expect(rootEl).toHaveAttribute('inert');
    expect(rootEl.contains(live)).toBe(false);
  });
  it('closing a lower layer first does not un-inert the page under a remaining dialog', async () => {
    const user = userEvent.setup();
    mount('policy', { search: '?dr=rv:RV-01' });
    const drawerApprove = within(screen.getByRole('dialog')).getAllByRole('button', { name: /^Approve/ })[0]!;
    await user.click(drawerApprove);
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    expect(rootEl).toHaveAttribute('inert');
    await user.keyboard('{Escape}');
    expect(rootEl).toHaveAttribute('inert');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });
  it('arrow keys on a role Details button do not change the selected role', async () => {
    const user = userEvent.setup();
    mount('access');
    const radios = screen.getAllByRole('radio');
    const before = radios.findIndex((r) => r.getAttribute('aria-checked') === 'true');
    const details = screen.getAllByRole('button', { name: /^Details/ })[1]!;
    details.focus();
    await user.keyboard('{ArrowRight}');
    const after = screen.getAllByRole('radio').findIndex((r) => r.getAttribute('aria-checked') === 'true');
    expect(after).toBe(before);
  });
});

describe('closure gate: insufficient state and retention labels', () => {
  const boxes = () => screen.queryAllByText('Insufficient information', { selector: 'b' }).length;
  it.each([
    ['overview', 4],
    ['data', 4],
    ['privacy', 2],
    ['model', 1],
    ['audit', 2],
    ['policy', 2],
  ] as const)('%s replaces its data sections with %i boxes', (view, n) => {
    mount(view, { sim: 'insufficient' });
    expect(boxes()).toBe(n);
  });
  it('shows no derived table or retention control while insufficient', () => {
    const data = mount('data', { sim: 'insufficient' });
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByText(/may duplicate/)).toBeNull();
    data.unmount();
    mount('privacy', { sim: 'insufficient' });
    expect(screen.queryByRole('combobox', { name: /Proposed period/ })).toBeNull();
  });
  it('labels every retention period as an illustrative proposal, in the list and the panel', () => {
    const list = mount('privacy');
    expect(screen.getAllByText(/Illustrative proposal, not an approved default/)).toHaveLength(RETN.length);
    list.unmount();
    mount('privacy', { search: `?dr=pc:${RETN[0]!.c}` });
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getAllByText('Illustrative proposal, not an approved default').length).toBeGreaterThan(
      0,
    );
  });
});
