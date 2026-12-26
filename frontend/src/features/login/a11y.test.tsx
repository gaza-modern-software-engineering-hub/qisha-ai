import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { startTransition } from 'react';
import { createRoot } from 'react-dom/client';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '../../i18n/i18n';
import LoginPage from './LoginPage';
import type { Authenticator } from './types';
import { useAttempt } from './useAttempt';

function renderLogin(authenticate?: Authenticator) {
  render(
    <I18nextProvider i18n={createI18n('en')}>
      <LoginPage authenticate={authenticate} />
    </I18nextProvider>,
  );
}
const live = () => screen.getByRole('status');
const identifier = () => screen.getByLabelText(/^Institutional identifier/);
const password = () => screen.getByLabelText(/^Password/);

beforeEach(() => window.localStorage.clear());

describe('errors on a field that already has focus', () => {
  it('are announced by the status region, again on every attempt', async () => {
    renderLogin();
    await userEvent.type(identifier(), 'INST-1');
    await userEvent.type(password(), '{Enter}');
    expect(password()).toHaveFocus();
    expect(live().textContent?.trim()).toBe('Enter your password.');
    const first = live().textContent;
    await userEvent.keyboard('{Enter}');
    expect(live().textContent).not.toBe(first);
    expect(live().textContent?.trim()).toBe('Enter your password.');
  });

  it('include the other invalid field', async () => {
    renderLogin();
    await userEvent.type(identifier(), '{Enter}');
    expect(live()).toHaveTextContent('Enter your institutional identifier. Enter your password.');
  });

  it('cover the verification code', async () => {
    renderLogin(async () => ({ verify: () => new Promise(() => {}) }));
    await userEvent.type(identifier(), 'INST-1');
    await userEvent.type(password(), 'synthetic{Enter}');
    const code = await screen.findByLabelText('Verification code');
    expect(code).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(live()).toHaveTextContent('Enter the digits shown in your authenticator app.');
  });
});

describe('progress announcements', () => {
  it('are not inside a busy region, in either step', async () => {
    renderLogin(async () => ({ verify: () => new Promise(() => {}) }));
    await userEvent.type(identifier(), 'INST-1');
    expect(live().closest('[aria-busy]')).toBeNull();
    await userEvent.type(password(), 'synthetic{Enter}');
    await userEvent.type(await screen.findByLabelText('Verification code'), '123456{Enter}');
    expect(live()).toHaveTextContent('Verifying');
    expect(live().closest('[aria-busy]')).toBeNull();
  });
});

describe('a result that arrives as the form is removed', () => {
  it('is treated as late, not as a success on the current page', async () => {
    const environment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    const before = environment.IS_REACT_ACT_ENVIRONMENT;
    environment.IS_REACT_ACT_ENVIRONMENT = false; // schedule like a browser does
    const host = document.body.appendChild(document.createElement('div'));
    const root = createRoot(host);
    const done = vi.fn();
    const late = vi.fn();
    let answer!: (value: string) => void;
    function Form() {
      const { run } = useAttempt(() => {});
      return (
        <button onClick={() => void run(() => new Promise<string>((r) => (answer = r)), { done, late })}>
          go
        </button>
      );
    }
    const changed = () =>
      new Promise<void>((resolve) => {
        const observer = new MutationObserver(() => {
          observer.disconnect();
          resolve();
        });
        observer.observe(host, { childList: true, subtree: true });
      });
    try {
      let next = changed();
      root.render(<Form />);
      await next;
      host.querySelector('button')!.click();
      next = changed();
      startTransition(() => root.render(null));
      await next; // removed from the page; deferred effects may not have run yet
      answer('session');
      await Promise.resolve();
      await Promise.resolve();
      expect(late).toHaveBeenCalledWith('session');
      expect(done).not.toHaveBeenCalled();
    } finally {
      act(() => root.unmount());
      host.remove();
      environment.IS_REACT_ACT_ENVIRONMENT = before;
    }
  });
});
