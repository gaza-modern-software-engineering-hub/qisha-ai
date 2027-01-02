import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import type { Dispatch } from 'react';
import { useTranslation } from 'react-i18next';
import { useReducedMotion } from '../login/useReducedMotion';
import type { StepContext } from './context';
import { ImportIcon } from './icons';
import { Stepper } from './Stepper';
import { MappingStep } from './steps/MappingStep';
import { PreviewStep } from './steps/PreviewStep';
import { ReviewStep } from './steps/ReviewStep';
import { SummaryStep } from './steps/SummaryStep';
import { UploadStep } from './steps/UploadStep';
import { ValidationStep } from './steps/ValidationStep';
import type { ImportDataset, PreviewState, StepId } from './types';
import { initialWizardState, wizardReducer, type WizardAction } from './wizard';
import { useT } from './i18nRich';
import styles from './DataImport.module.css';

export interface ImportWizardProps {
  /** Frontend dataset (synthetic fixture today). Not an API contract. */
  dataset: ImportDataset;
  /** Simulated data condition. Owned by the host (the development preview), never by this component. */
  previewState?: PreviewState;
  /** Called when the wizard returns the host to the normal condition ("Try again", "Replace file", reset). */
  onPreviewReset?: () => void;
  /** Short toast message (e.g. the shell's `notify`). */
  onNotify?: (message: string) => void;
}

const UPLOAD_TICK_MS = 110;
const RUN_TICK_MS = 90;
const RETRY_MS = 1700;
const ANNOUNCE_DELAY_MS = 30;

/**
 * Smart Data Import wizard: six steps driven by a typed reducer. Everything is SIMULATED: no file is read,
 * uploaded or stored, nothing is persisted, and no request is sent. All timers are cleaned up on change/unmount.
 */
export function ImportWizard({
  dataset,
  previewState = 'ready',
  onPreviewReset,
  onNotify,
}: ImportWizardProps) {
  const t = useT();
  const { i18n } = useTranslation();
  const reduced = useReducedMotion();
  const [state, rawDispatch] = useReducer(wizardReducer, dataset, initialWizardState);
  const rootRef = useRef<HTMLDivElement>(null);
  const liveRef = useRef<HTMLDivElement>(null);
  const announceTimer = useRef<number>(0);
  const pendingFocus = useRef<string | null>(null);
  const prev = useRef(state);
  // Previous step, used only to animate newly completed stepper nodes (derived during render, no effect).
  const [seenStep, setSeenStep] = useState<StepId>(state.step);
  const [prevStep, setPrevStep] = useState<StepId | 0>(0);
  if (seenStep !== state.step) {
    setPrevStep(seenStep);
    setSeenStep(state.step);
  }

  // Under reduced motion the simulated waits complete immediately.
  const dispatch: Dispatch<WizardAction> = useCallback(
    (action) => {
      rawDispatch(action);
      if (!reduced) return;
      if (action.type === 'SELECT_FILE') rawDispatch({ type: 'UPLOAD_COMPLETE' });
      if (action.type === 'START_RUN') rawDispatch({ type: 'RUN_COMPLETE' });
      if (action.type === 'RETRY_START') rawDispatch({ type: 'RETRY_DONE' });
    },
    [reduced],
  );

  const announce = useCallback((message: string) => {
    const el = liveRef.current;
    if (!el) return;
    el.textContent = '';
    window.clearTimeout(announceTimer.current);
    announceTimer.current = window.setTimeout(() => {
      el.textContent = message;
    }, ANNOUNCE_DELAY_MS);
  }, []);
  useEffect(() => () => window.clearTimeout(announceTimer.current), []);

  const requestFocus = useCallback((selector: string) => {
    pendingFocus.current = selector;
  }, []);
  // Focus requested by an event handler is applied after the render it caused.
  useEffect(() => {
    const selector = pendingFocus.current;
    if (!selector) return;
    pendingFocus.current = null;
    rootRef.current?.querySelector<HTMLElement>(selector)?.focus({ preventScroll: true });
  });

  useEffect(() => {
    document.title = t('title');
  }, [t, i18n.language]);

  // Simulated waits (each one cleaned up when its state ends or the wizard unmounts).
  useEffect(() => {
    if (state.upload.status !== 'uploading' || reduced) return;
    const id = window.setInterval(() => rawDispatch({ type: 'UPLOAD_TICK' }), UPLOAD_TICK_MS);
    return () => window.clearInterval(id);
  }, [state.upload.status, reduced]);

  useEffect(() => {
    if (state.run.status !== 'running' || reduced) return;
    const id = window.setInterval(() => rawDispatch({ type: 'RUN_TICK' }), RUN_TICK_MS);
    return () => window.clearInterval(id);
  }, [state.run.status, reduced]);

  useEffect(() => {
    if (state.retry !== 'running' || reduced) return;
    const id = window.setTimeout(() => rawDispatch({ type: 'RETRY_DONE' }), RETRY_MS);
    return () => window.clearTimeout(id);
  }, [state.retry, reduced]);

  // Announcements and focus management on transitions.
  useEffect(() => {
    const p = prev.current;
    prev.current = state;
    if (p.upload.status === 'uploading' && state.upload.status === 'ready') announce(t('up_done'));
    if (p.run.status === 'running' && state.run.status === 'done') {
      announce(t('x_t'));
      rootRef.current?.querySelector<HTMLElement>('[data-panel-title]')?.focus({ preventScroll: true });
    }
    if (p.retry === 'running' && state.retry === 'done') announce(t('xf_ok'));
    if (p.step !== state.step) {
      announce(t('a_step', { a: state.step, b: 6, x: t(`sn${state.step}`) }));
      rootRef.current?.querySelector<HTMLElement>('[data-panel-title]')?.focus({ preventScroll: true });
      rootRef.current?.scrollIntoView?.({ block: 'start', behavior: reduced ? 'auto' : 'smooth' });
    }
  }, [state, announce, t, reduced]);

  const ctx: StepContext = {
    data: dataset,
    state,
    dispatch,
    preview: previewState,
    resetPreview: () => onPreviewReset?.(),
    announce,
    notify: (message) => onNotify?.(message),
    requestFocus,
    reduced,
  };

  const Step = {
    1: UploadStep,
    2: PreviewStep,
    3: MappingStep,
    4: ValidationStep,
    5: ReviewStep,
    6: SummaryStep,
  }[state.step];

  return (
    <div className={styles.root} ref={rootRef}>
      <section className={styles.hero} aria-labelledby="import-h1">
        <div className={styles.hw}>
          <span className={styles.kick}>
            <i />
            <span>{t('kick')}</span>
          </span>
          <h1 id="import-h1">
            {t('h1a')} <em>{t('h1b')}</em>
          </h1>
          <p>{t('hsub')}</p>
        </div>
        <div className={styles.imPill} role="note">
          <ImportIcon name="info" />
          <span>
            <b>{t('pillB')}</b> {t('pillT')}
          </span>
        </div>
      </section>

      <Stepper state={state} onGo={(step) => dispatch({ type: 'GO', step })} prevStep={prevStep} />

      <div className={styles.stage}>
        <Step ctx={ctx} />
      </div>
      <div ref={liveRef} className={styles.sr} role="status" aria-live="polite" />
    </div>
  );
}
