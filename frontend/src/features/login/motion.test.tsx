import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import LoginPage from './LoginPage';

function mockReducedMotion(matches: boolean) {
  const add = vi.fn();
  const remove = vi.fn();
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({ matches, media, addEventListener: add, removeEventListener: remove })),
  });
  return { add, remove };
}

function Page() {
  useDocumentLocale();
  return <LoginPage />;
}

function renderPage() {
  return render(
    <I18nextProvider i18n={createI18n('en')}>
      <Page />
    </I18nextProvider>,
  );
}

type ListenerCall = [type: string, handler: EventListenerOrEventListenerObject, ...rest: unknown[]];
const mousemoveCalls = (spy: { mock: { calls: unknown[][] } }) =>
  (spy.mock.calls as ListenerCall[]).filter(([type]) => type === 'mousemove');

afterEach(() => {
  Reflect.deleteProperty(window, 'matchMedia');
  vi.restoreAllMocks();
});

describe('Motion and cleanup', () => {
  it('attaches no pointer parallax/glare listeners and switches language immediately under reduced motion', async () => {
    mockReducedMotion(true);
    const add = vi.spyOn(window, 'addEventListener');
    renderPage();
    expect(mousemoveCalls(add)).toHaveLength(0);
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    expect(document.documentElement.dir).toBe('rtl'); // no fade delay
  });

  it('attaches pointer listeners normally and removes every one on unmount', () => {
    mockReducedMotion(false);
    const add = vi.spyOn(window, 'addEventListener');
    const remove = vi.spyOn(window, 'removeEventListener');
    const { unmount } = renderPage();
    const added = mousemoveCalls(add);
    expect(added).toHaveLength(1);
    unmount();
    expect(mousemoveCalls(remove).map(([, handler]) => handler)).toContain(added[0][1]);
  });

  it('cancels the language fade timer when unmounted mid-transition', async () => {
    mockReducedMotion(false);
    const clear = vi.spyOn(window, 'clearTimeout');
    const { unmount } = renderPage();
    await userEvent.click(screen.getByRole('button', { name: 'العربية' }));
    unmount();
    expect(clear).toHaveBeenCalled();
    await act(async () => new Promise((r) => setTimeout(r, 300)));
    expect(document.documentElement.dir).not.toBe('rtl'); // the pending switch never fired
    await waitFor(() => expect(document.documentElement.lang).toBeTruthy());
  });

  it('follows live changes to the reduced-motion preference', () => {
    const { add, remove } = mockReducedMotion(false);
    const { unmount } = renderPage();
    expect(add).toHaveBeenCalledWith('change', expect.any(Function));
    unmount();
    expect(remove).toHaveBeenCalledWith('change', expect.any(Function));
  });
});
