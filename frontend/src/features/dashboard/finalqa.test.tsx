import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { useState } from 'react';
import { createI18n } from '../../i18n/i18n';
import { Dashboard } from './Dashboard';
import { syntheticDashboard } from './fixtures/syntheticDashboard';
import { buildDashboardModel } from './model';
import { DEFAULT_FILTERS, type DashboardFilters, type PeriodKey, type ProgramFilter } from './types';

function Host({ initial = DEFAULT_FILTERS }: { initial?: DashboardFilters }) {
  const [filters, setFilters] = useState(initial);
  return (
    <Dashboard
      dataset={syntheticDashboard}
      filters={filters}
      onFiltersChange={setFilters}
      onResetFilters={() => setFilters(DEFAULT_FILTERS)}
    />
  );
}

const kpiValues = (lng: 'en' | 'ar') =>
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <Host />
    </I18nextProvider>,
  );

beforeEach(() => {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({
      matches: media.includes('reduce'),
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
});
afterEach(() => Reflect.deleteProperty(window, 'matchMedia'));

describe('Final QA: skill-gap direction and markers', () => {
  it('positions fills and the reference marker with logical (RTL-safe) properties at the right percentages', () => {
    kpiValues('ar');
    const rows = screen.getAllByRole('group').filter((g) => g.querySelector('[class*="refTick"]'));
    expect(rows).toHaveLength(6);
    const model = buildDashboardModel(syntheticDashboard, DEFAULT_FILTERS);
    for (const row of rows) {
      const tick = row.querySelector<HTMLElement>('[class*="refTick"]')!;
      const fill = row.querySelector<HTMLElement>('[class*="fill"]')!;
      expect(tick.style.insetInlineStart).toBe(`${model.referenceLevel}%`);
      const value = Number(row.querySelector('b')!.textContent);
      expect(fill.style.inlineSize).toBe(`${value}%`);
    }
  });
});

describe('Final QA: KPI values match the model for every filter', () => {
  it.each([
    ['12m', 'all'],
    ['90d', 'p1'],
    ['30d', 'p2'],
    ['12m', 'p3'],
  ] as [PeriodKey, ProgramFilter][])('period %s / program %s', async (period, program) => {
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <Host initial={{ period, program }} />
      </I18nextProvider>,
    );
    const m = buildDashboardModel(syntheticDashboard, { period, program });
    const cards = screen.getAllByRole('region').filter((r) => r.className.includes('kpi'));
    expect(cards).toHaveLength(4);
    const text = cards.map((c) => c.textContent ?? '');
    expect(text[0]).toContain(String(m.kpis.participants));
    expect(text[1]).toContain(String(m.kpis.paired));
    expect(text[2]).toContain(`+${m.kpis.medianChange}`);
    expect(text[3]).toContain(`${m.kpis.completionRate}`);
    expect(m.kpis.paired).toBe(Math.round(syntheticDashboard.pairedRatio * m.kpis.participants));
  });

  it('updates the visible KPI when the period changes', async () => {
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <Host />
      </I18nextProvider>,
    );
    const first = () => within(screen.getAllByRole('region').find((r) => r.className.includes('kpi'))!);
    expect(first().getAllByText('128').length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole('button', { name: '30 days' }));
    const m = buildDashboardModel(syntheticDashboard, { period: '30d', program: 'all' });
    expect(first().getAllByText(String(m.kpis.participants)).length).toBeGreaterThan(0);
  });
});
