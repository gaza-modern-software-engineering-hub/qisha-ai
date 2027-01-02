import { useMemo, useState } from 'react';
import LoginPage from '../LoginPage';
import type { Authenticator } from '../types';
import styles from './LoginPreview.module.css';

/**
 * DEVELOPMENT-ONLY preview (route /dev/login-preview, stripped from production builds).
 * It simulates outcomes so the loading / failure / success states can be reviewed.
 * It is not authentication and must never be wired to the product route.
 */
type Scenario = 'failure' | 'loading' | 'success';

const SCENARIOS: ReadonlyArray<{ id: Scenario; label: string }> = [
  { id: 'failure', label: 'Failure (after 700 ms)' },
  { id: 'loading', label: 'Loading (never resolves)' },
  { id: 'success', label: 'Success (after 700 ms)' },
];

export default function LoginPreview() {
  const [scenario, setScenario] = useState<Scenario>('failure');
  const [succeeded, setSucceeded] = useState(false);

  const authenticate = useMemo<Authenticator>(
    () => () =>
      new Promise<void>((resolve, reject) => {
        if (scenario === 'loading') return;
        window.setTimeout(() => (scenario === 'success' ? resolve() : reject(new Error('simulated'))), 700);
      }),
    [scenario],
  );

  return (
    <>
      <div
        className={styles.bar}
        role="group"
        aria-label="Development preview controls (not part of the product)"
      >
        <strong>DEV PREVIEW</strong>
        {SCENARIOS.map((s) => (
          <button key={s.id} type="button" aria-pressed={scenario === s.id} onClick={() => setScenario(s.id)}>
            {s.label}
          </button>
        ))}
        {succeeded && <output>Simulated success. No session, token or redirect is created.</output>}
      </div>
      <LoginPage key={scenario} authenticate={authenticate} onSuccess={() => setSucceeded(true)} />
    </>
  );
}
