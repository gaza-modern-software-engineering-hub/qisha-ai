import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertIcon } from './icons';
import styles from './LoginForm.module.css';
import { createSessionTransport } from './sessionTransport';

type Known = 'maybe' | 'active' | 'none';

const TEXT: Record<Known, string> = {
  maybe: 'login.unconfirmed',
  active: 'login.sessionFound',
  none: 'login.sessionNone',
};

/** Warns that a session may be open on this device until a check settles it, and can end it. */
export function UnconfirmedNotice({ onContinue }: { onContinue?: () => void }) {
  const { t } = useTranslation();
  const messageRef = useRef<HTMLParagraphElement>(null);
  const [known, setKnown] = useState<Known>('maybe');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // The button that was pressed is replaced once the check settles, so focus moves to the outcome.
  useEffect(() => {
    if (known !== 'maybe') messageRef.current?.focus();
  }, [known]);

  async function attempt(action: () => Promise<Known>, problemKey: string) {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    try {
      setKnown(await action());
    } catch {
      setProblem(problemKey);
    } finally {
      setBusy(false);
    }
  }
  const check = () =>
    attempt(
      async () => ((await createSessionTransport().hasCurrentSession()) ? 'active' : 'none'),
      'session.unknown',
    );
  const signOut = () =>
    attempt(async () => {
      await createSessionTransport().signOut();
      return 'none';
    }, 'session.signOutFailed');

  return (
    <div className={`${styles.alert} ${styles.notice}`} role="alert">
      <AlertIcon />
      <div>
        <p ref={messageRef} tabIndex={-1}>
          {t(TEXT[known])}
        </p>
        {problem && <p>{t(problem)}</p>}
        {known !== 'none' && (
          <div className={styles.noticeActions}>
            {known === 'maybe' ? (
              <button type="button" aria-disabled={busy || undefined} onClick={check}>
                {t('login.checkSession')}
              </button>
            ) : (
              <>
                <button type="button" aria-disabled={busy || undefined} onClick={signOut}>
                  {t('session.signOut')}
                </button>
                <button type="button" aria-disabled={busy || undefined} onClick={onContinue}>
                  {t('login.continue')}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
