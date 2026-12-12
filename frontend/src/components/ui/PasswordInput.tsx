import { useState, type InputHTMLAttributes } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { Button } from './Button';
import { Field, fieldStyles } from './Field';

export interface PasswordInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'id' | 'type'> {
  label: string;
  hint?: string;
  error?: string;
  showLabel: string;
  hideLabel: string;
}

export function PasswordInput({
  label,
  hint,
  error,
  showLabel,
  hideLabel,
  className = '',
  ...rest
}: PasswordInputProps) {
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeOff : Eye;
  return (
    <Field label={label} hint={hint} error={error}>
      {(a11y) => (
        <div className={fieldStyles.row}>
          <input
            className={`${fieldStyles.control} ${className}`.trim()}
            type={visible ? 'text' : 'password'}
            autoComplete="current-password"
            {...a11y}
            {...rest}
          />
          <Button variant="secondary" aria-controls={a11y.id} onClick={() => setVisible((v) => !v)}>
            <Icon size={18} aria-hidden="true" />
            {visible ? hideLabel : showLabel}
          </Button>
        </div>
      )}
    </Field>
  );
}
