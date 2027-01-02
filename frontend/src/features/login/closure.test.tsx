import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '../../i18n/i18n';
import indexHtml from '../../../index.html?raw';
import faviconUrl from '../../../public/favicon.png?inline';
import LoginPage from './LoginPage';

function renderLogin(lng: 'en' | 'ar' = 'en') {
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <LoginPage />
    </I18nextProvider>,
  );
}

const live = () => screen.getByRole('status');

beforeEach(() => window.localStorage.clear());

describe('Favicon', () => {
  it('links a PNG favicon that exists as a square image', () => {
    expect(indexHtml).toMatch(/<link rel="icon" type="image\/png" href="\/favicon\.png"/);
    const bytes = Uint8Array.from(atob(faviconUrl.split(',')[1]), (c) => c.charCodeAt(0));
    const view = new DataView(bytes.buffer);
    expect(String.fromCharCode(...bytes.subarray(1, 4))).toBe('PNG');
    const [w, h] = [view.getUint32(16), view.getUint32(20)];
    expect(w).toBe(h); // 1:1 crop of the official mark, never stretched
  });
});

describe('Required fields', () => {
  it('marks both fields as required semantically while keeping custom validation', async () => {
    renderLogin();
    const id = screen.getByLabelText(/Institutional identifier/);
    const pw = screen.getByLabelText(/^Password/);
    expect(id).toBeRequired();
    expect(pw).toBeRequired();
    expect(id.closest('form')).toHaveAttribute('novalidate');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    expect(screen.getByText('Enter your institutional identifier.')).toBeInTheDocument(); // custom, not native
  });

  it('shows a visual marker and legend that are hidden from assistive tech (no double "required")', () => {
    renderLogin();
    expect(screen.getByText('* Required fields')).toHaveAttribute('aria-hidden', 'true');
    expect(screen.getByRole('textbox', { name: 'Institutional identifier' })).toBeInTheDocument(); // name excludes the asterisk
  });

  it('localizes the legend in Arabic', () => {
    renderLogin('ar');
    expect(screen.getByText('* الحقول المطلوبة')).toBeInTheDocument();
  });
});

describe('Validation announcements', () => {
  it('moves focus to the first invalid field and announces only the other message in the live region', async () => {
    renderLogin();
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    const id = screen.getByLabelText(/Institutional identifier/);
    expect(id).toHaveFocus();
    expect(id).toHaveAccessibleDescription('Enter your institutional identifier.'); // read on focus
    expect(live()).toHaveTextContent('Enter your password.'); // the field not focused
    expect(within(live()).queryByText(/institutional identifier/i)).toBeNull(); // no duplicate of the focused one
  });

  it('announces nothing extra when a single field is invalid', async () => {
    renderLogin();
    await userEvent.type(screen.getByLabelText(/Institutional identifier/), 'INST-1');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    expect(screen.getByLabelText(/^Password/)).toHaveFocus();
    expect(live().textContent?.trim()).toBe('');
  });

  it('does not re-announce while typing and clears once valid', async () => {
    renderLogin();
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    const before = live().textContent;
    await userEvent.type(screen.getByLabelText(/Institutional identifier/), 'A');
    expect(live().textContent).toBe(before);
    await userEvent.type(screen.getByLabelText(/^Password/), 'b');
    await userEvent.click(screen.getByRole('button', { name: /sign in|verifying/i }));
    expect(live().textContent).not.toMatch(/Enter your/);
  });

  it('announces the localized message in Arabic', async () => {
    renderLogin('ar');
    await userEvent.click(screen.getByRole('button', { name: /تسجيل الدخول/ }));
    expect(live()).toHaveTextContent('أدخل كلمة المرور.');
  });
});
