import { useCallback, useEffect, useRef, useState } from 'react';
import { SessionTransportError } from './sessionTransport';

export type AttemptStatus = 'idle' | 'submitting' | 'failed' | 'retry_ready';

/** One submission at a time, with failure details and any delay the server asked for. */
export function useAttempt() {
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const [status, setStatus] = useState<AttemptStatus>('idle');
  const [failure, setFailure] = useState<SessionTransportError | null>(null);
  // Time before which the server asked not to be called again; null when there is no such limit.
  const [retryAt, setRetryAt] = useState<number | null>(null);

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

  /** True while a submission is running or the server asked to wait. */
  const blocked = useCallback(() => inFlight.current || retryAt !== null, [retryAt]);

  /** Runs `action`, then `done` with its result or `refused` after a failure, unless unmounted. */
  const run = useCallback(
    async <T>(action: () => Promise<T>, done: (result: T) => void, refused?: () => void) => {
      if (blocked()) return;
      inFlight.current = true;
      setStatus('submitting');
      try {
        const result = await action();
        if (!mounted.current) return;
        setStatus('idle');
        done(result);
      } catch (error) {
        if (!mounted.current) return;
        const known = error instanceof SessionTransportError ? error : null;
        setFailure(known);
        if (known?.retryAfterSeconds) setRetryAt(Date.now() + known.retryAfterSeconds * 1000);
        setStatus('failed');
        refused?.();
      } finally {
        inFlight.current = false;
      }
    },
    [blocked],
  );

  const reset = useCallback(() => setStatus('idle'), []);

  return { status, failure, waiting: retryAt !== null, blocked, run, reset };
}
