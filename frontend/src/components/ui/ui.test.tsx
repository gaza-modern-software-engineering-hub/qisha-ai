import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Alert, Button, EmptyState, Input, LoadingState, PasswordInput, Select } from './index';

describe('ui primitives', () => {
  it('Button defaults to type=button', () => {
    render(<Button>Go</Button>);
    expect(screen.getByRole('button', { name: 'Go' })).toHaveAttribute('type', 'button');
  });

  it('Input links label, hint and error for assistive tech', () => {
    render(<Input label="Email" hint="Work address" error="Required" />);
    const input = screen.getByLabelText('Email');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input.getAttribute('aria-describedby')?.split(' ')).toHaveLength(2);
  });

  it('PasswordInput toggles visibility', async () => {
    render(<PasswordInput label="Password" showLabel="Show" hideLabel="Hide" />);
    const input = screen.getByLabelText('Password');
    expect(input).toHaveAttribute('type', 'password');
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(input).toHaveAttribute('type', 'text');
  });

  it('Select renders options', () => {
    render(<Select label="Role" options={[{ value: 'a', label: 'Alpha' }]} />);
    expect(screen.getByRole('combobox', { name: 'Role' })).toBeInTheDocument();
  });

  it('Alert uses alert role for errors and status otherwise', () => {
    const { rerender } = render(<Alert tone="error">Bad</Alert>);
    expect(screen.getByRole('alert')).toBeInTheDocument();
    rerender(<Alert>Fine</Alert>);
    expect(screen.getByRole('status')).toBeInTheDocument();
  });

  it('LoadingState and EmptyState expose content', () => {
    render(
      <>
        <LoadingState label="Loading" />
        <EmptyState title="Nothing yet" />
      </>,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    expect(screen.getByRole('heading', { name: 'Nothing yet' })).toBeInTheDocument();
  });
});
