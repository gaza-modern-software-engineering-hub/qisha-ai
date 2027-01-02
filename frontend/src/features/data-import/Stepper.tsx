import { useRef } from 'react';
import type { KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Num, useRich, useT } from './i18nRich';
import { ImportIcon } from './icons';
import type { StepId, WizardState } from './types';
import { STEP_IDS } from './types';
import { canJumpTo } from './wizard';
import styles from './DataImport.module.css';

/**
 * Stepper: a labelled `ol` (roving arrow/Home/End navigation, direction-aware) that becomes a compact bar ≤640px.
 * Only completed/visited steps up to the highest reached step are reachable, never after the run has started.
 */
export function Stepper({
  state,
  onGo,
  prevStep,
}: {
  state: WizardState;
  onGo: (s: StepId) => void;
  prevStep: StepId | 0;
}) {
  const t = useT();
  const rich = useRich();
  const { i18n } = useTranslation();
  const rtl = i18n.dir() === 'rtl';
  const listRef = useRef<HTMLOListElement>(null);
  const names = STEP_IDS.map((i) => t(`sn${i}`));
  const stepWord = (i: StepId) =>
    i < state.step ? t('st_done') : i === state.step ? t('st_current') : t('st_upcoming');

  const onKeyDown = (e: KeyboardEvent) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const buttons = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>('button') ?? []).filter(
      (b) => b.dataset.reachable === 'true',
    );
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const d = e.key === 'ArrowRight' ? (rtl ? -1 : 1) : e.key === 'ArrowLeft' ? (rtl ? 1 : -1) : 0;
    const j =
      e.key === 'Home'
        ? 0
        : e.key === 'End'
          ? buttons.length - 1
          : Math.max(0, Math.min(buttons.length - 1, i + d));
    e.preventDefault();
    buttons[j].focus();
  };

  return (
    <div className={styles.stpCard}>
      <nav aria-labelledby="import-stl">
        <span className={styles.sr} id="import-stl">
          {t('stepsl')}
        </span>
        <ol className={styles.stp} ref={listRef} onKeyDown={onKeyDown}>
          {STEP_IDS.map((i) => {
            const cls = i < state.step ? 'done' : i === state.step ? 'cur' : '';
            const can = canJumpTo(state, i);
            const reachable = can || i === state.step;
            const pop = cls === 'done' && prevStep !== 0 && i >= prevStep;
            return (
              <li key={i} className={`${cls ? styles[cls] : ''}${pop ? ` ${styles.pop}` : ''}`}>
                <button
                  type="button"
                  aria-current={i === state.step ? 'step' : undefined}
                  aria-disabled={!reachable || undefined}
                  tabIndex={reachable ? 0 : -1}
                  data-reachable={reachable}
                  aria-label={`${t('stepOf', { a: i, b: 6 })}: ${names[i - 1]} — ${stepWord(i)}`}
                  onClick={() => can && onGo(i)}
                >
                  <span className={styles.nd}>
                    {i < state.step ? <ImportIcon name="check" /> : <Num>{i}</Num>}
                  </span>
                  <span className={styles.lb}>{names[i - 1]}</span>
                </button>
              </li>
            );
          })}
        </ol>
        <div className={styles.stpM}>
          <div className={styles.r1}>
            <span className={styles.cur}>{names[state.step - 1]}</span>
            <span className={styles.cnt}>
              {rich('stepOf', { a: <Num>{state.step}</Num>, b: <Num>6</Num> })}
            </span>
          </div>
          <div className={styles.bars} aria-hidden="true">
            {STEP_IDS.map((i) => (
              <i key={i} className={i < state.step ? styles.on : i === state.step ? styles.cu : undefined} />
            ))}
          </div>
          {state.step < 6 && <div className={styles.nx}>{rich('nextIs', { x: names[state.step] })}</div>}
        </div>
      </nav>
    </div>
  );
}
