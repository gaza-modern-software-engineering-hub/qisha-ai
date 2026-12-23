import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import type { Authenticator, LoginStatus } from './types';

type FieldName = 'identifier' | 'password';

/**
 * Form logic only. Credentials are read from the (uncontrolled) inputs at submit time and
 * handed straight to `authenticate`; they are never kept in React state, storage or logs.
 */
export function useLoginForm(authenticate: Authenticator, onSuccess?: () => void) {
  const identifierRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const [invalid, setInvalid] = useState<Record<FieldName, boolean>>({ identifier: false, password: false });
  const [status, setStatus] = useState<LoginStatus>('idle');
  // Which invalid field (if any) must be announced by the live region. The first invalid field is
  // announced by focus + aria-describedby, so only the *other* one goes here (no duplicates).
  const [announce, setAnnounce] = useState<{ field: FieldName | null; attempt: number }>({
    field: null,
    attempt: 0,
  });

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const onSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (inFlight.current) return; // duplicate-submission guard
      const identifier = identifierRef.current?.value.trim() ?? '';
      const password = passwordRef.current?.value ?? '';
      const next = { identifier: identifier === '', password: password === '' };
      setInvalid(next);
      setAnnounce((prev) => ({
        field: next.identifier && next.password ? 'password' : null,
        attempt: next.identifier || next.password ? prev.attempt + 1 : prev.attempt,
      }));
      if (next.identifier || next.password) {
        setStatus('idle');
        (next.identifier ? identifierRef : passwordRef).current?.focus();
        return;
      }
      inFlight.current = true;
      setStatus('submitting');
      try {
        const result = await authenticate({ identifier, password });
        if (result === 'mfa_pending') {
          if (mounted.current) setStatus('mfa_pending');
          if (passwordRef.current) passwordRef.current.value = '';
          return;
        }
        if (mounted.current) {
          setStatus('succeeded');
          onSuccess?.();
        }
      } catch {
        if (mounted.current) setStatus('failed');
      } finally {
        inFlight.current = false;
      }
    },
    [authenticate, onSuccess],
  );

  const clearInvalid = useCallback(
    (field: FieldName) => setInvalid((prev) => (prev[field] ? { ...prev, [field]: false } : prev)),
    [],
  );

  return { identifierRef, passwordRef, invalid, announce, status, onSubmit, clearInvalid };
}
