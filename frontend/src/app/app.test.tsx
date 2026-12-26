import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { createI18n, LOCALE_STORAGE_KEY } from '../i18n/i18n';
import { routes } from './routes';

function renderAt(path: string) {
  const i18n = createI18n('en');
  render(
    <I18nextProvider i18n={i18n}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: [path] })} />
    </I18nextProvider>,
  );
  return i18n;
}

describe('app shell', () => {
  beforeEach(() => window.localStorage.clear());

  it('renders the foundation page with the official logo', () => {
    renderAt('/');
    expect(screen.getByRole('heading', { name: 'QISHA frontend foundation' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'QISHA' })).toBeInTheDocument();
  });

  it('switches to Arabic and flips document direction to RTL', async () => {
    renderAt('/');
    expect(document.documentElement.dir).toBe('ltr');
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    expect(document.documentElement.lang).toBe('ar');
    expect(document.documentElement.dir).toBe('rtl');
    await act(async () => {});
    expect(screen.getByRole('heading', { name: 'أساس واجهة قِسْها' })).toBeInTheDocument();
  });

  it('switches back from Arabic to English and restores LTR', async () => {
    renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    await userEvent.click(await screen.findByRole('button', { name: 'English' }));
    expect(document.documentElement.lang).toBe('en');
    expect(document.documentElement.dir).toBe('ltr');
    expect(await screen.findByRole('heading', { name: 'QISHA frontend foundation' })).toBeInTheDocument();
  });

  it('persists the chosen language and restores it in a new instance', async () => {
    const i18n = renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('ar');
    expect(createI18n().language).toBe('ar');
    await act(() => i18n.changeLanguage('en'));
    expect(createI18n().language).toBe('en');
  });

  it('ignores an invalid stored locale', () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'fr');
    expect(createI18n().language).toBe('en');
  });

  it('shows a not-found state for unknown routes', () => {
    renderAt('/nope');
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
  });
});
