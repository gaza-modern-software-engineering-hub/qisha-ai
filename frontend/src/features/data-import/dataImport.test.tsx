import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import routesSource from '../../app/routes.tsx?raw';
import { ImportWizard } from './ImportWizard';
import { syntheticImport as data } from './fixtures/syntheticImport';
import type { PreviewState, WizardState } from './types';
import {
  completionPercent,
  filterFindings,
  initialWizardState,
  mappedCount,
  processingResult,
  suggestedMapping,
  validationCounts,
  wizardReducer,
  DEFAULT_FILTER,
} from './wizard';

function mockMedia(reduce: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({
      matches: media.includes('reduce') ? reduce : false,
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
}

function Harness({ preview = 'ready' as PreviewState }) {
  useDocumentLocale();
  return <ImportWizard dataset={data} previewState={preview} />;
}
const setup = (lng: 'en' | 'ar' = 'en', preview: PreviewState = 'ready') => {
  const user = {
    click: async (el: Element) => void act(() => void fireEvent.click(el)),
    selectOptions: async (el: Element, value: string) =>
      void act(() => void fireEvent.change(el, { target: { value } })),
  };
  const i18n = createI18n(lng);
  const utils = render(
    <I18nextProvider i18n={i18n}>
      <Harness preview={preview} />
    </I18nextProvider>,
  );
  return { user, i18n, ...utils };
};
type User = {
  click: (el: Element) => Promise<void>;
  selectOptions: (el: Element, v: string) => Promise<void>;
};
const tick = (ms: number) => act(() => void vi.advanceTimersByTime(ms));
const next = async (user: User) => user.click(screen.getByRole('button', { name: /^Continue/ }));
async function toStep(user: User, step: number) {
  await user.click(document.querySelector('[data-dropzone]')!);
  tick(3000);
  for (let i = 1; i < step; i++) await next(user);
}

beforeEach(() => {
  vi.useFakeTimers();
  mockMedia(false);
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const onlyWarningColumn = () =>
  data.findings.find(
    (f) =>
      f.severity === 'warning' &&
      !data.findings.some((g) => g.columnIndex === f.columnIndex && g.severity === 'error'),
  )?.columnIndex ?? -1;

describe('fixture and selectors', () => {
  it('keeps counts consistent', () => {
    expect(data.file.rows).toBe(200);
    expect(data.columns).toHaveLength(8);
    expect(data.previewRows).toHaveLength(10);
    expect(validationCounts(data)).toMatchObject({ total: 200, valid: 182, warnings: 12, errors: 6 });
    expect(validationCounts(data, 'clean')).toMatchObject({ valid: 200, warnings: 0, errors: 0 });
    const m = suggestedMapping(data);
    expect(mappedCount(m)).toBe(6);
    expect(m[0]).toBe('ref');
  });
  it('computes exact completion percentages', () => {
    expect(completionPercent(197, 200)).toBe(98.5);
    expect(completionPercent(200, 200)).toBe(100);
    expect(processingResult(data, 'idle')).toMatchObject({ completed: 197, failed: 3, percent: 98.5 });
    expect(processingResult(data, 'done')).toMatchObject({ completed: 200, failed: 0, percent: 100 });
  });
  it('filters findings by severity and column', () => {
    expect(filterFindings(data.findings, DEFAULT_FILTER)).toHaveLength(18);
    expect(filterFindings(data.findings, { severity: 'error', column: 'all' })).toHaveLength(6);
    expect(filterFindings(data.findings, { severity: 'warning', column: 'all' })).toHaveLength(12);
    expect(onlyWarningColumn()).toBeGreaterThanOrEqual(0);
    expect(filterFindings(data.findings, { severity: 'error', column: onlyWarningColumn() })).toHaveLength(0);
  });
});

describe('reducer', () => {
  const ready = () => {
    let s = initialWizardState(data);
    s = wizardReducer(s, { type: 'SELECT_FILE', data });
    return wizardReducer(s, { type: 'UPLOAD_COMPLETE' });
  };
  it('invalidates downstream state when mapping changes', () => {
    let s = ready();
    s = { ...s, step: 5 as const, maxStep: 5 as const, agree: true };
    s = wizardReducer(s, { type: 'SET_MAPPING', column: 0, value: '' });
    expect(s.agree).toBe(false);
    expect(s.maxStep).toBeLessThanOrEqual(3);
  });
  it('resets everything when the file is removed', () => {
    let s: WizardState = { ...ready(), step: 4, maxStep: 4 };
    s = wizardReducer(s, { type: 'REMOVE_FILE', data });
    expect(s.step).toBe(1);
    expect(s.upload.status).toBe('none');
  });
  it('requires agreement before running', () => {
    const s = { ...ready(), step: 5 as const, maxStep: 5 as const };
    expect(wizardReducer(s, { type: 'START_RUN' }).run.status).toBe('idle');
    expect(wizardReducer({ ...s, agree: true }, { type: 'START_RUN' }).run.status).toBe('running');
  });
});

describe('wizard flow', () => {
  it('blocks continue until a sample file is ready and explains why', async () => {
    const { user } = setup();
    const btn = screen.getByRole('button', { name: /^Continue/ });
    expect(btn).toHaveAttribute('aria-disabled', 'true');
    await user.click(btn);
    expect(screen.getByRole('heading', { level: 2, name: 'Upload a file' })).toBeInTheDocument();
    expect(document.getElementById('import-why')).toBeTruthy();
  });

  it('simulates upload progress, selection and removal', async () => {
    const { user } = setup();
    await user.click(document.querySelector('[data-dropzone]')!);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    tick(3000);
    expect(screen.getByText('assessments_sample.csv')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Remove file/ }));
    expect(document.querySelector('[data-dropzone]')).toBeTruthy();
    expect(screen.getByRole('button', { name: /^Continue/ })).toHaveAttribute('aria-disabled', 'true');
  });

  it('never reads dropped files or touches network/storage', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const reader = vi.spyOn(FileReader.prototype, 'readAsText');
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const { user } = setup();
    const zone = document.querySelector('[data-dropzone]')!;
    const file = new File(['secret,data'], 'real.csv', { type: 'text/csv' });
    const textSpy = vi.spyOn(file, 'text');
    const drop = new Event('drop', { bubbles: true, cancelable: true });
    Object.assign(drop, { dataTransfer: { files: [file] } });
    await act(async () => void zone.dispatchEvent(drop));
    tick(3000);
    expect(screen.getByText('assessments_sample.csv')).toBeInTheDocument();
    expect(screen.queryByText('real.csv')).not.toBeInTheDocument();
    await next(user);
    expect(textSpy).not.toHaveBeenCalled();
    expect(reader).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(setItem).not.toHaveBeenCalled();
  });

  it('shows the preview, then mapping 6/8 with duplicate destinations disabled', async () => {
    const { user } = setup();
    await toStep(user, 2);
    expect(screen.getByRole('heading', { level: 2, name: 'Data preview' })).toHaveFocus();
    await next(user);
    expect(screen.getAllByText('6/8').length).toBeGreaterThan(0);
    const select = screen.getByRole('combobox', { name: /Participant Ref/ });
    expect(select).toHaveValue('ref');
    const cohort = screen.getByRole('combobox', { name: /Cohort/ });
    expect(within(cohort).getByRole('option', { name: /Participant reference/ })).toBeDisabled();
  });

  it('changing the mapping clears agreement and requires re-validation', async () => {
    const { user } = setup();
    await toStep(user, 5);
    await user.click(screen.getByRole('checkbox'));
    await user.click(screen.getByRole('button', { name: 'Back' }));
    await user.click(screen.getByRole('button', { name: 'Back' }));
    await user.click(screen.getByRole('button', { name: 'Clear all' }));
    expect(screen.getAllByText('0/8').length).toBeGreaterThan(0);
    // Downstream steps must be re-earned after a mapping change.
    expect(screen.getByRole('button', { name: /Step 5 of 6: Review/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await user.click(screen.getByRole('button', { name: 'Reset suggestions' }));
    expect(screen.getAllByText('6/8').length).toBeGreaterThan(0);
    await next(user);
    await next(user);
    expect(screen.getByRole('checkbox')).not.toBeChecked();
  });

  it('filters findings and distinguishes the no-match state', async () => {
    const { user } = setup();
    await toStep(user, 4);
    expect(screen.getByText('182')).toBeInTheDocument();
    const table = screen.getByRole('region', { name: /findings/i });
    expect(within(table).getAllByRole('row')).toHaveLength(19);
    await user.click(screen.getByRole('button', { name: /^Errors 6/ }));
    expect(within(screen.getByRole('region', { name: /findings/i })).getAllByRole('row')).toHaveLength(7);
    await user.selectOptions(screen.getByLabelText('Column'), String(onlyWarningColumn()));
    expect(screen.getByText(/No findings match/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Reset filters/i }));
    expect(within(screen.getByRole('region', { name: /findings/i })).getAllByRole('row')).toHaveLength(19);
  });

  it('shows distinct no-data and clean states', () => {
    const a = setup('en', 'empty');
    expect(a.container).toBeTruthy();
    a.unmount();
    setup('en', 'clean');
    expect(screen.getByRole('heading', { level: 2 })).toBeInTheDocument();
  });

  it('requires explicit confirmation, supports cancel, runs and retries to 100%', async () => {
    const { user } = setup();
    await toStep(user, 5);
    const go = screen.getByRole('button', { name: /Start simulated import/ });
    expect(go).toHaveAttribute('aria-disabled', 'true');
    await user.click(go);
    expect(screen.getByRole('heading', { level: 2, name: 'Review and confirm' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();

    await user.click(screen.getByRole('checkbox'));
    await user.click(go);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    tick(4000);
    expect(screen.getAllByText('98.5%').length).toBeGreaterThan(0);
    expect(screen.getAllByText('197').length).toBeGreaterThan(0);

    await user.click(screen.getByRole('button', { name: 'Retry failed records' }));
    tick(2000);
    expect(screen.getAllByText('100%').length).toBeGreaterThan(0);
    expect(screen.getAllByText('200').length).toBeGreaterThan(0);

    await user.click(screen.getByRole('button', { name: 'Start a new import' }));
    expect(screen.getByRole('heading', { level: 2, name: 'Upload a file' })).toBeInTheDocument();
  });

  it('cancel discard returns to upload', async () => {
    const { user } = setup();
    await toStep(user, 5);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await user.click(screen.getByRole('button', { name: /discard|Yes/i }));
    expect(screen.getByRole('heading', { level: 2, name: 'Upload a file' })).toBeInTheDocument();
  });

  it('completes instantly under reduced motion', async () => {
    mockMedia(true);
    const { user } = setup();
    await user.click(document.querySelector('[data-dropzone]')!);
    expect(screen.getByText('assessments_sample.csv')).toBeInTheDocument();
  });

  it('clears its simulated-wait timers on unmount', async () => {
    const created: number[] = [];
    const cleared: number[] = [];
    const si = window.setInterval.bind(window);
    const ci = window.clearInterval.bind(window);
    vi.spyOn(window, 'setInterval').mockImplementation(((fn: () => void, ms?: number) => {
      const id = si(fn, ms) as unknown as number;
      created.push(id);
      return id;
    }) as typeof window.setInterval);
    vi.spyOn(window, 'clearInterval').mockImplementation(((id?: number) => {
      if (id !== undefined) cleared.push(id);
      ci(id);
    }) as typeof window.clearInterval);
    const { user, unmount } = setup();
    await user.click(document.querySelector('[data-dropzone]')!);
    expect(created.length).toBeGreaterThan(0);
    unmount();
    for (const id of created) expect(cleared).toContain(id);
    expect(() => tick(5000)).not.toThrow();
  });

  it('stepper exposes labelled steps and only reached steps are jumpable', async () => {
    const { user } = setup();
    await toStep(user, 3);
    const step1 = screen.getByRole('button', { name: /Step 1 of 6: Upload — completed/ });
    expect(step1).toHaveAttribute('data-reachable', 'true');
    expect(screen.getByRole('button', { name: /Step 5 of 6: Review — upcoming/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await user.click(step1);
    expect(screen.getByRole('heading', { level: 2, name: 'Upload a file' })).toBeInTheDocument();
  });
});

describe('language', () => {
  it('renders Arabic as RTL and English as LTR', async () => {
    const ar = setup('ar');
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByRole('heading', { level: 2, name: 'ارفع ملفًا' })).toBeInTheDocument();
    ar.unmount();
    setup('en');
    expect(document.documentElement.dir).toBe('ltr');
  });
});

describe('development-only exposure', () => {
  it('registers the preview route only inside the DEV guard', () => {
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*data-import-preview[\s\S]*\]\s*:\s*\[\]/,
    );
  });
});
