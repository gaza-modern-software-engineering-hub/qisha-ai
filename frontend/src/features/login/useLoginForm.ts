import { useCallback, useRef, useState, type FormEvent } from 'react';
import type { Authenticator, PendingVerification } from './types';
import { signOutQuietly, useAttempt } from './useAttempt';

type FieldName = 'identifier' | 'password';

/**
 * Form logic only. Credentials are read from the (uncontrolled) inputs at submit time and
 * handed straight to `authenticate`; they are never kept in React state, storage or logs.
 */
export function useLoginForm(
  authenticate: Authenticator,
  onUnconfirmed: () => void,
  onSuccess?: () => void,
  onPending?: (pending: PendingVerification) => void,
) {
  const identifierRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const { status, failure, waiting, blocked, run, reset } = useAttempt(onUnconfirmed);
  const [mfaPending, setMfaPending] = useState(false);
  const [invalid, setInvalid] = useState<Record<FieldName, boolean>>({ identifier: false, password: false });
  // Errors the live region must announce. Moving focus to the first invalid field announces its error
  // through aria-describedby; the other one, and one on an already focused field, go here.
  const [announce, setAnnounce] = useState<{ fields: FieldName[]; attempt: number }>({
    fields: [],
    attempt: 0,
  });

  const onSubmit = useCallback(
    (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (blocked()) return; // duplicate submission, or too early to retry
      const identifier = identifierRef.current?.value.trim() ?? '';
      const password = passwordRef.current?.value ?? '';
      const next = { identifier: identifier === '', password: password === '' };
      setMfaPending(false);
      setInvalid(next);
      if (next.identifier || next.password) {
        const first: FieldName = next.identifier ? 'identifier' : 'password';
        const target = (next.identifier ? identifierRef : passwordRef).current;
        const fields: FieldName[] = target === document.activeElement ? [first] : [];
        if (next.identifier && next.password) fields.push('password');
        setAnnounce((prev) => ({ fields, attempt: prev.attempt + 1 }));
        reset();
        target?.focus();
        return;
      }
      setAnnounce((prev) => ({ fields: [], attempt: prev.attempt }));
      void run(() => authenticate({ identifier, password }), {
        done: (result) => {
          if (!result || (result !== 'mfa_pending' && 'signOut' in result)) {
            onSuccess?.();
            return;
          }
          if (passwordRef.current) passwordRef.current.value = '';
          if (result === 'mfa_pending') setMfaPending(true);
          else onPending?.(result);
        },
        late: (result) => {
          if (result && result !== 'mfa_pending' && 'signOut' in result) signOutQuietly(result);
        },
      });
    },
    [authenticate, onSuccess, onPending, blocked, run, reset],
  );

  const clearInvalid = useCallback(
    (field: FieldName) => setInvalid((prev) => (prev[field] ? { ...prev, [field]: false } : prev)),
    [],
  );

  return {
    identifierRef,
    passwordRef,
    invalid,
    announce,
    status,
    mfaPending,
    failure,
    waiting,
    onSubmit,
    clearInvalid,
  };
}
