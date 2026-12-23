import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { SessionTransportError } from './sessionTransport';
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
  const [failure, setFailure] = useState<SessionTransportError | null>(null);
  // Time before which the server asked not to be called again; null when there is no such limit.
  const [retryAt, setRetryAt] = useState<number | null>(null);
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

  useEffect(() => {
    if (retryAt === null) return;
    // Polls instead of one long timer: browsers fire timers beyond 2^31 ms immediately.
    const timer = window.setInterval(() => {
      if (Date.now() < retryAt) return;
      setRetryAt(null);
      setStatus('retry_ready');
    }, 1000);
    return () => window.clearInterval(timer);
  }, [retryAt]);

  const onSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (inFlight.current || retryAt !== null) return; // duplicate submission, or too early to retry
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
      } catch (error) {
        if (!mounted.current) return;
        const known = error instanceof SessionTransportError ? error : null;
        setFailure(known);
        if (known?.retryAfterSeconds) setRetryAt(Date.now() + known.retryAfterSeconds * 1000);
        setStatus('failed');
      } finally {
        inFlight.current = false;
      }
    },
    [authenticate, onSuccess, retryAt],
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
    failure,
    waiting: retryAt !== null,
    onSubmit,
    clearInvalid,
  };
}
