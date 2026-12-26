import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { SessionTransportError } from './sessionTransport';
import type { OpenedSession } from './types';

export type AttemptStatus = 'idle' | 'submitting' | 'failed' | 'retry_ready';

interface AttemptHandlers<T> {
  done: (result: T) => void;
  failed?: (failure: SessionTransportError | null) => void;
  /** The action succeeded after the form was removed, so nobody will use its result. */
  late?: (result: T) => void;
}

/**
 * One submission at a time, with failure details and any delay the server asked for.
 * An unconfirmed sign-in outlives the attempt, so it is handed to `onUnconfirmed` instead.
 */
export function useAttempt(onUnconfirmed: () => void) {
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const [status, setStatus] = useState<AttemptStatus>('idle');
  const [failure, setFailure] = useState<SessionTransportError | null>(null);
  // Time before which the server asked not to be called again; null when there is no such limit.
  const [retryAt, setRetryAt] = useState<number | null>(null);

  // A layout effect, so this changes in the same step that removes the form. A passive effect runs
  // later, and a reply arriving in between would be taken as success on the page the visitor left.
  useLayoutEffect(() => {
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

  const run = useCallback(
    async <T>(action: () => Promise<T>, { done, failed, late }: AttemptHandlers<T>) => {
      if (blocked()) return;
      inFlight.current = true;
      setStatus('submitting');
      let result: T;
      try {
        result = await action();
      } catch (error) {
        if (!mounted.current) return;
        const known = error instanceof SessionTransportError ? error : null;
        setFailure(known);
        if (known?.retryAfterSeconds) setRetryAt(Date.now() + known.retryAfterSeconds * 1000);
        if (known?.kind === 'unconfirmed') {
          setStatus('idle');
          onUnconfirmed();
        } else {
          setStatus('failed');
        }
        failed?.(known);
        return;
      } finally {
        inFlight.current = false;
      }
      if (!mounted.current) {
        late?.(result);
        return;
      }
      setStatus('idle');
      try {
        done(result);
      } catch (error) {
        // Sign-in worked; only what follows it failed, so the session may still be open.
        reportError(error);
        onUnconfirmed();
      }
    },
    [blocked, onUnconfirmed],
  );

  const reset = useCallback(() => setStatus('idle'), []);

  return { status, failure, waiting: retryAt !== null, blocked, run, reset };
}

/** Best effort: the form is gone, so there is nobody to tell about a failure. */
export function signOutQuietly(session: OpenedSession): void {
  session.signOut().catch(() => {});
}
