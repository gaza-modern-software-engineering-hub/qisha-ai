// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync, readdirSync } from 'node:fs';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter } from 'react-router';
import { DEV_ROUTES } from '../../app/devNavigation';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { syntheticAdapter } from '../assessments/adapter';
import { createMemoryRouter } from 'react-router';
import en from '../../locales/en.json';
import ar from '../../locales/ar.json';
import { PAGE_SIZE } from './OverviewView';
import { SkillPassportPage } from './SkillPassportPage';
import { twoCohorts } from './fixtures/twoCohorts';
import { pathFor, SP_BASE, type SpView } from './paths';
import type { SpSim } from './types';

const data = syntheticAdapter.getDataset();
const css: string = readFileSync('src/features/skill-passport/SkillPassport.module.css', 'utf8');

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

function mount(
  view: SpView = 'overview',
  ref?: string,
  opts: {
    sim?: SpSim;
    lng?: 'en' | 'ar';
    search?: string;
    onRetry?: () => void;
    data?: typeof data;
  } = {},
) {
  const { sim = 'ready', lng = 'en', search = '', onRetry = vi.fn(), data: ds = data } = opts;
  return render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter initialEntries={[`${pathFor(view, ref ?? 'P-1002')}${search}`]}>
        <Wrap>
          <SkillPassportPage data={ds} view={view} participantRef={ref} sim={sim} onRetry={onRetry} />
        </Wrap>
      </MemoryRouter>
    </I18nextProvider>,
    { container: rootEl },
  );
}

const rowsOf = (name: RegExp | string) => {
  const table = screen.getByRole('table', { name });
  return within(table)
    .getAllByRole('row')
    .filter((r) => !within(r).queryAllByRole('columnheader').length);
};

describe('Overview', () => {
  it('derives the KPI summary from the fixture (24 / 11 / 10 / 3 / 39)', () => {
    mount();
    const kpis = within(screen.getByRole('list'));
    const items = kpis.getAllByRole('listitem').map((x) => x.textContent ?? '');
    expect(items[0]).toContain('24');
    expect(items[1]).toContain('11');
    expect(items[2]).toContain('10');
    expect(items[3]).toContain('3');
    expect(items[4]).toContain('39');
  });
  it('lists eight records per page and paginates', async () => {
    const user = userEvent.setup();
    mount();
    expect(PAGE_SIZE).toBe(8);
    expect(rowsOf('Participant directory')).toHaveLength(8);
    expect(screen.getByText('Showing 1–8 of 24')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Page 3' }));
    expect(screen.getByText('Showing 17–24 of 24')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
  });
  it('returns to page 1 when a filter changes', async () => {
    const user = userEvent.setup();
    mount();
    await user.click(screen.getByRole('button', { name: 'Page 2' }));
    expect(screen.getByText(/^Showing 9–/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Evidence'), 'partial');
    expect(screen.getByText(/^Showing 1–/)).toBeInTheDocument();
  });
  it('offers only the cohorts of the chosen program and shows removable chips', async () => {
    const user = userEvent.setup();
    mount();
    const cohort = screen.getByLabelText('Cohort') as HTMLSelectElement;
    const all = cohort.options.length;
    await user.selectOptions(screen.getByLabelText('Program'), 'PRG-01');
    expect((screen.getByLabelText('Cohort') as HTMLSelectElement).options.length).toBeLessThan(all);
    expect(screen.getByRole('button', { name: /Remove filter: Leadership Essentials/ })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect((screen.getByLabelText('Cohort') as HTMLSelectElement).options.length).toBe(all);
  });
  it('searches by participant reference and shows a no-results state with reset', async () => {
    const user = userEvent.setup();
    mount();
    await user.type(screen.getByLabelText('Search'), '1022');
    expect(rowsOf('Participant directory')).toHaveLength(1);
    await user.clear(screen.getByLabelText('Search'));
    await user.type(screen.getByLabelText('Search'), 'zzz');
    expect(screen.getByText('No participants match these filters')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: /reset filters/i }).at(-1)!);
    expect(rowsOf('Participant directory')).toHaveLength(8);
  });
  it('filters by skill scope and keeps statuses inside it', async () => {
    const user = userEvent.setup();
    mount();
    await user.selectOptions(screen.getByLabelText('Skill'), 'empathy');
    const summary = screen.getAllByRole('status').find((e) => /of 24 participants/.test(e.textContent ?? ''));
    const shown = Number(summary?.textContent?.match(/^(\d+)/)?.[1] ?? NaN);
    expect(shown).toBeGreaterThan(0);
    expect(shown).toBeLessThan(24);
  });
});

describe('Individual passport', () => {
  it('P-1009 splits complete pairs from incomplete skills and lists the records', () => {
    mount('passport', 'P-1009');
    expect(screen.getByRole('heading', { name: /Skills with complete paired evidence/ })).toHaveTextContent(
      '3',
    );
    expect(
      screen.getByRole('heading', { name: /Skills with missing or incomplete evidence/ }),
    ).toHaveTextContent('3');
    expect(rowsOf('Assessment records')).toHaveLength(4);
  });
  it('P-1022 has no scores and never shows a zero in place of a missing value', () => {
    mount('passport', 'P-1022');
    expect(screen.getByText('No recorded skill evidence yet')).toBeInTheDocument();
    const text = document.body.textContent ?? '';
    expect(text).not.toMatch(/\bPre\s*0\b|\bPost\s*0\b/);
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
  });
  it('shows the data limitations and does not claim verification', () => {
    mount('passport', 'P-1002');
    expect(screen.getByText(/not an accredited certificate/i)).toBeInTheDocument();
    expect(screen.queryByText(/verified competency|certified/i)).not.toBeInTheDocument();
  });
  it('links only to existing module routes', () => {
    mount('passport', 'P-1002');
    expect(screen.getByRole('link', { name: 'Participant Profile' })).toHaveAttribute(
      'href',
      '/dev/training-preview/participants/P-1002',
    );
    expect(screen.getByRole('link', { name: 'Assessment History' })).toHaveAttribute(
      'href',
      '/dev/assessments-preview/history/P-1002',
    );
  });
  it('shows no personal information beyond the reference', () => {
    mount('passport', 'P-1002');
    expect(document.body.textContent).not.toMatch(/@|\bphone\b|\bemail\b|\baddress\b/i);
  });
});

describe('Skill profile & progress', () => {
  it('P-1001 (pre only) shows the post lane as not recorded and the insufficient timeline state', () => {
    mount('profile', 'P-1001');
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
    expect(screen.getByText('Not enough recorded assessments')).toBeInTheDocument();
  });
  it('P-1002 draws bars with an accessible name and a table alternative', async () => {
    const user = userEvent.setup();
    mount('profile', 'P-1002');
    expect(screen.getAllByRole('group', { name: /Communication: Pre 40, Post 63/ }).length).toBeGreaterThan(
      0,
    );
    await user.click(screen.getAllByRole('button', { name: 'Table' })[0]);
    expect(screen.getByRole('table', { name: /Leadership Essentials/ })).toBeInTheDocument();
  });
  it('only joins pre and post within one program and says so for several programs', () => {
    mount('profile', 'P-1002');
    expect(screen.getByText(/never joined/i)).toBeInTheDocument();
    expect(
      screen
        .getAllByRole('region', { name: 'Recorded assessments over time' })
        .some((r) => r.getAttribute('tabindex') === '0'),
    ).toBe(true);
  });
  it('has no radar chart, level, readiness or ranking', () => {
    mount('profile', 'P-1002');
    expect(document.querySelector('svg[data-radar]')).toBeNull();
    expect(document.body.textContent).not.toMatch(/radar|competency level|readiness score|rank #/i);
  });
});

describe('Evidence & history', () => {
  it('orders the timeline chronologically and can reverse it', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    const dates = () =>
      Array.from(document.querySelectorAll('ol > li time')).map((t) => t.getAttribute('datetime') ?? '');
    const asc = dates();
    expect([...asc].sort()).toEqual(asc);
    await user.selectOptions(screen.getByLabelText('Order'), 'desc');
    expect(dates()).toEqual([...asc].reverse());
  });
  it('expands skill results with aria-expanded/aria-controls', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    const btn = screen.getAllByRole('button', { name: /Skill results/ })[0];
    expect(btn).toHaveAttribute('aria-expanded', 'false');
    await user.click(btn);
    expect(btn).toHaveAttribute('aria-expanded', 'true');
    expect(document.getElementById(btn.getAttribute('aria-controls')!)).toBeVisible();
  });
  it('filters by type and skill and shows an empty result clearly', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    await user.selectOptions(screen.getByLabelText('Type'), 'pre');
    expect(document.querySelectorAll('ol > li time')).toHaveLength(2);
    await user.selectOptions(screen.getByLabelText('Type'), 'all');
    const prog = screen.getByLabelText('Program') as HTMLSelectElement;
    const wc = Array.from(prog.options).find((o) => /Workplace Communication/.test(o.textContent ?? ''))!;
    await user.selectOptions(prog, wc.value);
    // "Planning" is only assessed in Leadership Essentials, so this combination has no evidence.
    const sk = screen.getByLabelText('Skill') as HTMLSelectElement;
    const planning = Array.from(sk.options).find((o) => o.textContent === 'Planning')!;
    await user.selectOptions(sk, planning.value);
    expect(screen.getByText('No evidence matches these filters')).toBeInTheDocument();
  });
  it('lists records that are awaiting or scheduled without a score', () => {
    mount('evidence', 'P-1009');
    expect(screen.getAllByText('Awaiting').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
  });
  it('offers a table alternative', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    await user.click(screen.getByRole('button', { name: 'Table' }));
    expect(screen.getByRole('table', { name: 'Evidence timeline' })).toBeInTheDocument();
  });
});

describe('Record dialog', () => {
  it('has an accessible name, focuses its title, traps focus, closes on Escape and restores focus', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    const opener = screen.getAllByRole('button', { name: /^Assessment details/ })[0];
    opener.focus();
    await user.click(opener);
    const dlg = screen.getByRole('dialog', { name: /Assessment record preview/ });
    expect(dlg).toHaveAttribute('aria-modal', 'true');
    expect(document.activeElement).toBe(within(dlg).getByRole('heading'));
    expect(rootEl).toHaveAttribute('inert');
    expect(document.body.style.overflow).toBe('hidden');
    // Tab never leaves the dialog.
    for (let i = 0; i < 6; i++) {
      await user.tab();
      expect(dlg.contains(document.activeElement)).toBe(true);
    }
    await user.tab({ shift: true });
    expect(dlg.contains(document.activeElement)).toBe(true);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(rootEl).not.toHaveAttribute('inert');
    expect(document.body.style.overflow).toBe('');
    expect(document.activeElement).toBe(opener);
  });
  it('shows a genuine missing skill score as not recorded, not zero', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1009');
    const scheduled = screen.getAllByRole('button', { name: /^Assessment details/ }).at(-1)!;
    await user.click(scheduled);
    const dlg = screen.getByRole('dialog');
    expect(within(dlg).getAllByText('Not recorded').length).toBeGreaterThan(0);
  });
});

describe('review follow-ups', () => {
  it('keeps Escape and focus inside the dialog after a click on non-interactive dialog text', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    await user.click(screen.getAllByRole('button', { name: /^Assessment details/ })[0]);
    const dlg = screen.getByRole('dialog');
    await user.click(within(dlg).getByText('Type'));
    expect(dlg.contains(document.activeElement)).toBe(true);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
  it('says so when duplicated or unmatched source records are left out', () => {
    const dup = { ...data, records: [...data.records, data.records[0]] };
    mount('overview', undefined, { data: dup });
    expect(screen.getByText(/duplicated or have no matching enrolment/)).toBeInTheDocument();
  });
  it('shows no such note for the clean fixture', () => {
    mount('overview');
    expect(screen.queryByText(/duplicated or have no matching enrolment/)).not.toBeInTheDocument();
  });
  it('isolates the latest-recorded date as LTR in Arabic', () => {
    mount('overview', undefined, { lng: 'ar' });
    const times = Array.from(document.querySelectorAll('time'));
    expect(times.length).toBeGreaterThan(0);
    times.forEach((t) => expect(t.closest('bdi')).toHaveAttribute('dir', 'ltr'));
  });
  it('keeps chart geometry logical so bars, axis and dots mirror together (stylesheet contract)', () => {
    const rules = css.replace(/\/\*[\s\S]*?\*\//g, '');
    expect(rules.match(/\.axis\s*\{[^}]*\}/)?.[0]).not.toMatch(/direction:\s*ltr/);
    expect(rules).not.toMatch(/margin:\s*-22px 0 0 -22px/);
    expect(rules).not.toMatch(/padding:\s*2px 4px 2px 12px/);
  });
});

describe('same program in two cohorts', () => {
  const labels = (name: string) =>
    Array.from((screen.getByLabelText(name) as HTMLSelectElement).options).map((o) => [
      o.value,
      o.textContent,
    ]);

  (['profile', 'evidence'] as const).forEach((view) => {
    it(`${view}: offers one filter value per enrolment, not one per program`, () => {
      mount(view, 'P-1002', { data: twoCohorts });
      const values = labels('Program').map(([v]) => v);
      expect(new Set(values).size).toBe(values.length);
      expect(labels('Program').filter(([, l]) => /Leadership Essentials/.test(l ?? ''))).toHaveLength(2);
    });
  });
  it('profile: choosing one cohort shows only that enrolment', async () => {
    const user = userEvent.setup();
    mount('profile', 'P-1002', { data: twoCohorts });
    await user.selectOptions(screen.getByLabelText('Program'), 'PRG-01|B');
    const cards = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent ?? '');
    expect(cards.filter((c) => /Leadership Essentials/.test(c))).toEqual([
      expect.stringContaining('Cohort B'),
    ]);
    expect(cards.join()).not.toMatch(/Cohort A/);
  });
  it('evidence: choosing one cohort lists only its records', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002', { data: twoCohorts });
    await user.selectOptions(screen.getByLabelText('Program'), 'PRG-01|B');
    const text = Array.from(document.querySelectorAll('ol > li time')).map(
      (t) => t.closest('li')?.textContent ?? '',
    );
    expect(text).toHaveLength(2);
    text.forEach((x) => expect(x).toContain('-second'));
  });
  it('labels time lanes by enrolment, not as several programs', () => {
    mount('profile', 'P-1002', { data: twoCohorts, search: '' });
    expect(document.body.textContent).not.toMatch(/3 programs/);
  });
});

describe('closure corrections', () => {
  it('wraps Shift+Tab from the first dialog control to the last, without leaving the dialog', async () => {
    const user = userEvent.setup();
    mount('evidence', 'P-1002');
    await user.click(screen.getAllByRole('button', { name: /^Assessment details/ })[0]);
    const dlg = within(screen.getByRole('dialog'));
    dlg.getByRole('link').focus();
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(dlg.getByRole('button', { name: 'Close' }));
    await user.tab();
    expect(document.activeElement).toBe(dlg.getByRole('link'));
  });
  (['passport', 'evidence'] as const).forEach((view) => {
    it(`${view}: each record button is named after its record`, () => {
      mount(view, 'P-1002');
      const names = screen
        .getAllByRole('button', { name: /^Assessment details/ })
        .map((b) => b.getAttribute('aria-label'));
      expect(names.every((n) => /A-1002-/.test(n ?? ''))).toBe(true);
      expect(new Set(names).size).toBe(names.length);
    });
  });
  it('describes each KPI bar with what the percentage is of', () => {
    mount();
    expect(
      screen.getByRole('img', { name: 'Evidence available: 46% of participants in view' }),
    ).toBeVisible();
  });
  it('reads a difference as text rather than an aria-label on a plain span', () => {
    mount('passport', 'P-1002');
    expect(document.querySelectorAll('span[aria-label]:not([role])')).toHaveLength(0);
    expect(screen.getAllByText(/^difference \+23/).length).toBeGreaterThan(0);
  });
  it('counts completed assessments that have no recorded score', () => {
    const unscored = {
      ...data,
      records: data.records.map((r) => (r.id === 'A-1002-01-post' ? { ...r, score: null } : r)),
    };
    mount('evidence', 'P-1002', { data: unscored });
    expect(screen.getByText(/1 completed without a score/)).toBeInTheDocument();
  });
  it.each([
    [1, 'نقطة'],
    [2, 'نقطتان'],
    [3, 'نقاط'],
    [11, 'نقطة'],
    [100, 'نقطة'],
  ])('pluralises the Arabic unit for %i', (count, word) => {
    expect(createI18n('ar').t('skillPassport.pts', { count })).toBe(word);
  });
  it('orders document records with equal dates by reference, whatever the source order', () => {
    const sameDay = (r: (typeof data.records)[number]) =>
      r.participantRef === 'P-1002' ? { ...r, date: '2026-10-01' } : r;
    const ids = (records: typeof data.records) => {
      const view = mount('preview', 'P-1002', { data: { ...data, records } });
      const found = within(screen.getByRole('article'))
        .getAllByText(/^A-1002-\d\d-(pre|post)$/)
        .map((n) => n.textContent);
      view.unmount();
      rootEl = document.createElement('div');
      rootEl.id = 'root';
      document.body.append(rootEl);
      return found;
    };
    const forward = ids(data.records.map(sameDay));
    expect(forward).toEqual([...forward].sort());
    expect(ids([...data.records].reverse().map(sameDay))).toEqual(forward);
  });
  it('does not word the timeline as improvement', () => {
    mount('profile', 'P-1001');
    expect(document.body.textContent).not.toMatch(/progress over time|improv/i);
  });
});

describe('Document preview', () => {
  it('keeps the paper light, shows the light logo, limitations and synthetic wording', () => {
    mount('preview', 'P-1009');
    const paper = screen.getByRole('article');
    expect(within(paper).getByRole('img', { name: 'Skill Passport' })).toHaveAttribute('data-logo', 'light');
    expect(within(paper).getByText('Limitations and notes')).toBeInTheDocument();
    expect(within(paper).getByText('All data is synthetic.')).toBeInTheDocument();
    expect(within(paper).getByText(/Not an official or verified document/)).toBeInTheDocument();
  });
  it('keeps PDF export disabled and offers no certificate, code, QR or sharing', () => {
    mount('preview', 'P-1009');
    expect(screen.getByRole('button', { name: /Export PDF/ })).toHaveAttribute('aria-disabled', 'true');
    expect(document.body.textContent).not.toMatch(/verification code|QR|share link|print/i);
    expect(document.querySelector('canvas,svg[data-qr]')).toBeNull();
  });
  it('derives its numbers from the fixture', () => {
    mount('preview', 'P-1002');
    expect(within(screen.getByRole('article')).getAllByText('A-1002-01-post').length).toBeGreaterThan(0);
  });
});

describe('eight UI states', () => {
  it('loading is an announced busy status', () => {
    mount('overview', undefined, { sim: 'loading' });
    expect(screen.getByRole('status', { name: 'Loading Skill Passport' })).toHaveAttribute(
      'aria-busy',
      'true',
    );
  });
  it('empty fabricates nothing', () => {
    mount('overview', undefined, { sim: 'empty' });
    expect(screen.getByText('No Skill Passport records yet')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
  it('error is an alert with a working retry', async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();
    mount('overview', undefined, { sim: 'error', onRetry });
    expect(screen.getByRole('alert')).toHaveTextContent('Skill Passport could not be loaded');
    await user.click(screen.getByRole('button', { name: /try again/i }));
    expect(onRetry).toHaveBeenCalled();
  });
  it('no results', () => {
    mount('overview', undefined, { sim: 'noresults' });
    expect(screen.getByText('No participants match these filters')).toBeInTheDocument();
  });
  it('missing data, insufficient evidence and partial history are reachable participant scenarios', () => {
    mount('passport', 'P-1022');
    expect(screen.getByText('No recorded skill evidence yet')).toBeInTheDocument();
  });
  it('an unknown participant reference gets a clear state and a way back', () => {
    mount('passport', 'P-9999');
    expect(screen.getByText('This participant reference was not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Directory/ })).toHaveAttribute('href', SP_BASE);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('section navigation', () => {
  it('moves focus with Arrow, Home and End (reading direction aware)', () => {
    mount('overview');
    const nav = screen.getByRole('navigation', { name: 'Skill Passport sections' });
    const links = within(nav).getAllByRole('link');
    expect(links).toHaveLength(5);
    links[0].focus();
    fireEvent.keyDown(links[0], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(links[1]);
    fireEvent.keyDown(links[1], { key: 'End' });
    expect(document.activeElement).toBe(links[4]);
    fireEvent.keyDown(links[4], { key: 'Home' });
    expect(document.activeElement).toBe(links[0]);
  });
  it('reverses the arrows in Arabic', () => {
    mount('overview', undefined, { lng: 'ar' });
    const nav = screen.getByRole('navigation', { name: 'أقسام جواز المهارات' });
    const links = within(nav).getAllByRole('link');
    links[0].focus();
    fireEvent.keyDown(links[0], { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(links[1]);
    fireEvent.keyDown(links[1], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(links[0]);
  });
  it('marks the current section and links the others to the remembered participant', () => {
    mount('profile', 'P-1013');
    const nav = screen.getByRole('navigation', { name: 'Skill Passport sections' });
    expect(within(nav).getByRole('link', { name: /Profile/ })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).getByRole('link', { name: /Evidence/ })).toHaveAttribute(
      'href',
      '/dev/skill-passport-preview/P-1013/evidence',
    );
  });
});

describe('Arabic RTL', () => {
  it('sets rtl, isolates identifiers and dates, keeps Latin digits and uses the preferred terms', () => {
    mount('passport', 'P-1002', { lng: 'ar' });
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByRole('heading', { name: 'P-1002' }).querySelector('bdi')).toHaveAttribute(
      'dir',
      'ltr',
    );
    document.querySelectorAll('time').forEach((t) => expect(t.closest('bdi')).toHaveAttribute('dir', 'ltr'));
    expect(document.body.textContent).toMatch(/أدلة مقترنة مكتملة/);
    expect(document.body.textContent).toMatch(/مسجّل/);
    expect(document.body.textContent).not.toMatch(/[٠-٩]/);
    expect(document.body.textContent).not.toMatch(/موثّق|معتمد\b.*كفاءة/);
  });
  it('renders every view in Arabic without missing keys', () => {
    (['overview', 'passport', 'profile', 'evidence', 'preview'] as SpView[]).forEach((v) => {
      const { unmount } = mount(v, v === 'overview' ? undefined : 'P-1009', { lng: 'ar' });
      expect(document.body.textContent).not.toMatch(/skillPassport\./);
      unmount();
      rootEl = document.createElement('div');
      rootEl.id = 'root';
      document.body.append(rootEl);
    });
  });
});

describe('localisation parity', () => {
  const a = (en as unknown as Record<string, Record<string, string>>).skillPassport;
  const b = (ar as unknown as Record<string, Record<string, string>>).skillPassport;
  it('has the same keys and placeholders in both languages', () => {
    expect(Object.keys(a).sort()).toEqual(Object.keys(b).sort());
    const ph = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort().join();
    Object.keys(a).forEach((k) => expect(ph(b[k]), k).toBe(ph(a[k])));
  });
  it('defines every key the module uses', () => {
    const dir = 'src/features/skill-passport';
    const files: string[] = readdirSync(dir).filter((f: string) => /\.tsx$/.test(f) && !/\.test\./.test(f));
    const used = new Set<string>();
    files.forEach((f) => {
      const src: string = readFileSync(`${dir}/${f}`, 'utf8');
      for (const m of src.matchAll(/\bt\(\s*'([\w]+)'/g)) used.add(m[1]);
    });
    // Plural keys are stored with an i18next suffix.
    expect([...used].filter((k) => !(k in a) && !(`${k}_other` in a))).toEqual([]);
  });
  it('avoids wording that implies credentials or verified competency', () => {
    const text = Object.values(b).join(' ');
    expect(text).not.toMatch(/موثّق|مُعتمد|مصدّق/);
  });
});

describe('DEV-only boundaries', () => {
  it('registers all five routes only inside the DEV-guarded block', () => {
    [
      '',
      '/:participantRef',
      '/:participantRef/profile',
      '/:participantRef/evidence',
      '/:participantRef/preview',
    ].forEach((s) => {
      const router = createMemoryRouter(routes, {
        initialEntries: [`${SP_BASE}${s.replace(':participantRef', 'P-1002')}`],
      });
      expect(router.state.matches.at(-1)?.route.path).toBe(`${SP_BASE}${s}`);
    });
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*skill-passport-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('skill-passport');
    expect(DEV_ROUTES.passport).toBe(SP_BASE);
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
        !f.includes('src/features/skill-passport/') &&
        /skill-passport/.test(readFileSync(f, 'utf8')),
    );
    expect(users.sort()).toEqual(['src/app/devNavigation.ts', 'src/app/routes.tsx']);
  });
  it('reaches into other features only through one shared seam (no UI or CSS elsewhere)', () => {
    const dir = 'src/features/skill-passport';
    const files: string[] = readdirSync(dir).filter((f: string) => /\.tsx?$/.test(f) && !/\.test\./.test(f));
    const offenders = files.filter((f) => {
      if (f === 'shared.ts') return false;
      const src: string = readFileSync(`${dir}/${f}`, 'utf8');
      return /from '\.\.\/(training|analytics|assessments|dashboard|data-import|login|ai-insights)\/(ui|icons|charts|[\w/]*\.module\.css)'/.test(
        src,
      );
    });
    expect(offenders).toEqual([]);
  });
  it('has no AI assistant, scoring contract or backend call', () => {
    const dir = 'src/features/skill-passport';
    const src = (readdirSync(dir) as string[])
      .filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f))
      .map((f) => readFileSync(`${dir}/${f}`, 'utf8'))
      .join('\n');
    expect(src).not.toMatch(/fetch\(|XMLHttpRequest|axios|openai|chatbot|assistant/i);
  });
});

describe('theme, size and touch rules (stylesheet contract)', () => {
  it('uses the semantic gold-outline token and no hard-coded theme colours outside the document paper', () => {
    expect(css).toContain('var(--color-pre-outline)');
    // Everything before the always-light document paper section must use theme tokens only.
    const outside = css.replace(/\/\*[\s\S]*?\*\//g, '').split(/^\.paper \{/m)[0];
    expect(outside).not.toMatch(/#[0-9a-fA-F]{6}\b/);
  });
  it('keeps the document paper light in every theme', () => {
    expect(css).toMatch(/\.paper\s*\{[^}]*background:\s*#ffffff/);
  });
  it('never sets text below 12px', () => {
    const sizes = [...css.matchAll(/font-size:\s*([\d.]+)px/g)].map((m) => Number(m[1]));
    expect(Math.min(...sizes)).toBeGreaterThanOrEqual(12);
  });
  it('gives interactive controls a 44px target and phone inputs 16px', () => {
    ['.tabs a', '.ex', '.refLink', '.pg button', '.seg button', '.link'].forEach((sel) => {
      const m = css.match(new RegExp(`${sel.replace('.', '\\.')}\\s*\\{[^}]*\\}`));
      expect(m?.[0], sel).toMatch(/(min-block-size|min-inline-size):\s*44px/);
    });
    expect(css).toMatch(/max-width:\s*480px\)\s*\{[\s\S]*font-size:\s*16px/);
  });
  it('does not hide horizontal overflow globally', () => {
    expect(css).not.toMatch(/overflow-x:\s*hidden/);
  });
  it('respects reduced motion', () => {
    expect(css).toContain('prefers-reduced-motion: reduce');
  });
});
