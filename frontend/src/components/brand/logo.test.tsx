import { render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '../../i18n/i18n';
import FoundationPage from '../../pages/FoundationPage';
import { LOGO_SIZES } from './Logo';

describe('logo sizes', () => {
  it('keeps every approved size', () => {
    expect(LOGO_SIZES).toMatchObject({ sidebar: 140, rail: 38, login: 210, loginCompact: 182 });
  });
  it('takes the foundation page logo from the shared sizes and keeps its original appearance (148px)', () => {
    expect(LOGO_SIZES.foundation).toBe(148);
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <FoundationPage />
      </I18nextProvider>,
    );
    expect(screen.getByRole('img', { name: 'QISHA' })).toHaveAttribute(
      'width',
      String(LOGO_SIZES.foundation),
    );
  });
});
