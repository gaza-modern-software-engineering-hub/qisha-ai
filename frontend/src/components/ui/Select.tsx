import type { SelectHTMLAttributes } from 'react';
import { Field, fieldStyles } from './Field';

export interface SelectOption {
  value: string;
  label: string;
}

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'id' | 'children'> {
  label: string;
  options: SelectOption[];
  hint?: string;
  error?: string;
}

export function Select({ label, options, hint, error, className = '', ...rest }: SelectProps) {
  return (
    <Field label={label} hint={hint} error={error}>
      {(a11y) => (
        <select className={`${fieldStyles.control} ${className}`.trim()} {...a11y} {...rest}>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}
