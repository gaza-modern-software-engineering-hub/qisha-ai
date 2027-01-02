import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Button, Card, Input, PasswordInput, Select } from './index';

describe('Card', () => {
  it('renders children and forwards props', () => {
    render(
      <Card data-testid="card" aria-label="Summary">
        Body
      </Card>,
    );
    expect(screen.getByTestId('card')).toHaveTextContent('Body');
    expect(screen.getByLabelText('Summary')).toBeInTheDocument();
  });
});

describe('disabled controls', () => {
  it('disabled Button ignores clicks and is not focusable', async () => {
    const onClick = vi.fn();
    render(
      <Button disabled onClick={onClick}>
        Save
      </Button>,
    );
    const button = screen.getByRole('button', { name: 'Save' });
    expect(button).toBeDisabled();
    await userEvent.click(button);
    await userEvent.tab();
    expect(onClick).not.toHaveBeenCalled();
    expect(button).not.toHaveFocus();
  });

  it('disabled Input and Select reject typing and focus', async () => {
    render(
      <>
        <Input label="Name" disabled />
        <Select label="Role" disabled options={[{ value: 'a', label: 'Alpha' }]} />
      </>,
    );
    const input = screen.getByLabelText('Name');
    await userEvent.type(input, 'abc');
    expect(input).toBeDisabled();
    expect(input).toHaveValue('');
    await userEvent.tab();
    expect(screen.getByRole('combobox', { name: 'Role' })).toBeDisabled();
    expect(document.body).toHaveFocus();
  });
});

describe('keyboard', () => {
  it('Tab visits controls in DOM order and Enter/Space activate buttons', async () => {
    const onClick = vi.fn();
    render(
      <>
        <Input label="Email" />
        <PasswordInput label="Password" showLabel="Show" hideLabel="Hide" />
        <Button onClick={onClick}>Submit</Button>
      </>,
    );
    await userEvent.tab();
    expect(screen.getByLabelText('Email')).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByLabelText('Password')).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole('button', { name: 'Show' })).toHaveFocus();
    await userEvent.tab();
    const submit = screen.getByRole('button', { name: 'Submit' });
    expect(submit).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard(' ');
    expect(onClick).toHaveBeenCalledTimes(2);
  });
});

describe('PasswordInput accessibility', () => {
  it('toggle name changes Show/Hide, has no aria-pressed, and keeps focus', async () => {
    render(<PasswordInput label="Password" showLabel="Show" hideLabel="Hide" />);
    const input = screen.getByLabelText('Password');
    const toggle = screen.getByRole('button', { name: 'Show' });
    expect(toggle).not.toHaveAttribute('aria-pressed');
    expect(toggle).toHaveAttribute('aria-controls', input.id);
    toggle.focus();
    await userEvent.keyboard('{Enter}');
    expect(input).toHaveAttribute('type', 'text');
    const hide = screen.getByRole('button', { name: 'Hide' });
    expect(hide).toHaveFocus();
    await userEvent.keyboard(' ');
    expect(input).toHaveAttribute('type', 'password');
    expect(screen.getByRole('button', { name: 'Show' })).toBeInTheDocument();
  });
});
