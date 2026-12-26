import type { InputHTMLAttributes } from 'react';
import { Field, fieldStyles } from './Field';

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'id'> {
  label: string;
  hint?: string;
  error?: string;
}

export function Input({ label, hint, error, className = '', ...rest }: InputProps) {
  return (
    <Field label={label} hint={hint} error={error}>
      {(a11y) => <input className={`${fieldStyles.control} ${className}`.trim()} {...a11y} {...rest} />}
    </Field>
  );
}
