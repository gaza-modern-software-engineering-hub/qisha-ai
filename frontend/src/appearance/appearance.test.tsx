// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync } from 'node:fs';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router';
import { createI18n } from '../i18n/i18n';
import {
  APPEARANCE_STORAGE_KEY,
  bootScript,
  getAppearanceSnapshot,
  resetAppearanceForTests,
  resolveTheme,
  setAppearancePreference,
} from './appearance';
import { AppearanceMenu } from './AppearanceMenu';

type Listener = () => void;
let systemDark = false;
const listeners = new Set<Listener>();
const installMatchMedia = () =>
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: (media: string) => ({
      get matches() {
        return systemDark;
      },
      media,
      addEventListener: (_: string, l: Listener) => listeners.add(l),
      removeEventListener: (_: string, l: Listener) => listeners.delete(l),
    }),
  });

const mount = (lng: 'en' | 'ar' = 'en') =>
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter>
        <AppearanceMenu />
      </MemoryRouter>
    </I18nextProvider>,
  );

beforeEach(() => {
  systemDark = false;
  listeners.clear();
  installMatchMedia();
  localStorage.clear();
  resetAppearanceForTests();
  document.documentElement.removeAttribute('data-theme');
  document.documentElement.removeAttribute('data-appearance');
});
afterEach(() => vi.restoreAllMocks());

describe('appearance model', () => {
  it('defaults to System and resolves it from the OS preference', () => {
    expect(getAppearanceSnapshot()).toEqual({ preference: 'system', resolved: 'light' });
    expect(resolveTheme('system', true)).toBe('dark');
    expect(resolveTheme('light', true)).toBe('light');
    expect(resolveTheme('dark', false)).toBe('dark');
  });
  it('applies data-theme, data-appearance and color-scheme to <html>', () => {
    setAppearancePreference('dark');
    const root = document.documentElement;
    expect(root.dataset.theme).toBe('dark');
    expect(root.dataset.appearance).toBe('dark');
    expect(root.style.colorScheme).toBe('dark');
  });
  it('persists only the preference value under one key', () => {
    setAppearancePreference('dark');
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe('dark');
    expect(localStorage.length).toBe(1);
  });
  it('restores a stored preference and ignores invalid stored values', () => {
    localStorage.setItem(APPEARANCE_STORAGE_KEY, 'dark');
    expect(getAppearanceSnapshot().resolved).toBe('dark');
    resetAppearanceForTests();
    localStorage.setItem(APPEARANCE_STORAGE_KEY, '<script>');
    expect(getAppearanceSnapshot().preference).toBe('system');
  });
  it('follows live OS changes only while the preference is System', () => {
    getAppearanceSnapshot();
    systemDark = true;
    act(() => listeners.forEach((l) => l()));
    expect(document.documentElement.dataset.theme).toBe('dark');
    setAppearancePreference('light');
    systemDark = true;
    act(() => listeners.forEach((l) => l()));
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(getAppearanceSnapshot().resolved).toBe('light');
    // Back to System: it re-resolves from the current OS value.
    setAppearancePreference('system');
    expect(getAppearanceSnapshot()).toEqual({ preference: 'system', resolved: 'dark' });
    expect(document.documentElement.style.colorScheme).toBe('dark');
    systemDark = false;
    act(() => listeners.forEach((l) => l()));
    expect(document.documentElement.dataset.theme).toBe('light');
  });
  it('keeps working when the storage object itself throws, and the boot script never throws', () => {
    vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
      throw new Error('denied');
    });
    expect(() => getAppearanceSnapshot()).not.toThrow();
    expect(() => setAppearancePreference('dark')).not.toThrow();
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(() => new Function(bootScript)()).not.toThrow();
  });
  it('syncs across tabs through the storage event and when storage is cleared elsewhere', () => {
    getAppearanceSnapshot();
    localStorage.setItem(APPEARANCE_STORAGE_KEY, 'dark');
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: APPEARANCE_STORAGE_KEY }));
    });
    expect(document.documentElement.dataset.theme).toBe('dark');
    localStorage.clear();
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: null }));
    });
    expect(getAppearanceSnapshot().preference).toBe('system');
  });
  it('keeps working when storage is unavailable (read and write both throw)', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(() => getAppearanceSnapshot()).not.toThrow();
    expect(() => setAppearancePreference('dark')).not.toThrow();
    expect(getAppearanceSnapshot().preference).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
  });
  it('works without matchMedia', () => {
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: undefined });
    resetAppearanceForTests();
    expect(getAppearanceSnapshot().resolved).toBe('light');
  });
  it('keeps the inline boot script in index.html identical to the module', () => {
    const html: string = readFileSync('index.html', 'utf8');
    // Prettier may re-wrap the inline script, so compare without whitespace.
    const squash = (v: string) => v.replace(/[\s;()]+/g, '');
    expect(squash(html)).toContain(squash(bootScript));
  });
  it('boot script sets the theme before paint from the stored preference', () => {
    localStorage.setItem(APPEARANCE_STORAGE_KEY, 'dark');
    new Function(bootScript)();
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    localStorage.setItem(APPEARANCE_STORAGE_KEY, 'system');
    new Function(bootScript)();
    expect(document.documentElement.getAttribute('data-appearance')).toBe('system');
  });
});

describe('appearance menu', () => {
  it('is an accessible menu with three radio options (EN)', () => {
    mount();
    const btn = screen.getByRole('button', { name: /Appearance/ });
    expect(btn).toHaveAttribute('aria-haspopup', 'menu');
    fireEvent.click(btn);
    const items = screen.getAllByRole('menuitemradio');
    expect(items.map((i) => i.textContent)).toEqual(['Light', 'Dark', 'System']);
    expect(items[2]).toHaveAttribute('aria-checked', 'true');
  });
  it('selecting Dark applies and persists it, and closes the menu', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Appearance/ }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Dark' }));
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe('dark');
    expect(screen.queryByRole('menu')).toBeNull();
  });
  it('supports keyboard: arrows/Home/End move focus, Enter selects, Escape closes and returns focus', () => {
    mount();
    const btn = screen.getByRole('button', { name: /Appearance/ });
    fireEvent.click(btn);
    const menu = screen.getByRole('menu');
    const items = screen.getAllByRole('menuitemradio');
    act(() => items[2].focus());
    fireEvent.keyDown(items[2], { key: 'ArrowDown' });
    expect(items[0]).toHaveFocus(); // wraps
    fireEvent.keyDown(items[0], { key: 'End' });
    expect(items[2]).toHaveFocus();
    fireEvent.keyDown(items[2], { key: 'Home' });
    expect(items[0]).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    expect(items[2]).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
    expect(btn).toHaveFocus();
    fireEvent.click(btn);
    const dark = screen.getByRole('menuitemradio', { name: 'Dark' });
    act(() => dark.focus());
    fireEvent.click(dark); // Enter / Space on a button fire click
    expect(document.documentElement.dataset.theme).toBe('dark');
  });
  it('mirrors the left and right arrows in right-to-left layouts', () => {
    mount('ar');
    document.documentElement.dir = 'rtl';
    fireEvent.click(screen.getByRole('button', { name: /المظهر/ }));
    const items = screen.getAllByRole('menuitemradio');
    act(() => items[0].focus());
    fireEvent.keyDown(items[0], { key: 'ArrowLeft' });
    expect(items[1]).toHaveFocus();
    fireEvent.keyDown(items[1], { key: 'ArrowRight' });
    expect(items[0]).toHaveFocus();
    document.documentElement.dir = '';
  });
  it('is localised in Arabic', () => {
    mount('ar');
    fireEvent.click(screen.getByRole('button', { name: /المظهر/ }));
    expect(screen.getAllByRole('menuitemradio').map((i) => i.textContent)).toEqual([
      'فاتح',
      'داكن',
      'النظام',
    ]);
  });
  it('survives a language switch and route navigation without resetting the appearance', async () => {
    setAppearancePreference('dark');
    const i18n = createI18n('en');
    const router = createMemoryRouter(
      [
        { path: '/a', element: <AppearanceMenu /> },
        { path: '/b', element: <AppearanceMenu /> },
      ],
      { initialEntries: ['/a'] },
    );
    render(
      <I18nextProvider i18n={i18n}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    await act(async () => {
      await i18n.changeLanguage('ar');
    });
    expect(document.documentElement.dataset.theme).toBe('dark');
    await act(async () => {
      await router.navigate('/b');
    });
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe('dark');
    fireEvent.click(screen.getByRole('button', { name: /المظهر/ }));
    expect(screen.getByRole('menuitemradio', { name: 'داكن' })).toHaveAttribute('aria-checked', 'true');
  });
});
