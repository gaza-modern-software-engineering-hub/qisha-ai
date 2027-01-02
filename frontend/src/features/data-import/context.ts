import type { Dispatch } from 'react';
import type { ImportDataset, PreviewState, WizardState } from './types';
import type { WizardAction } from './wizard';

/** Everything a step needs. Steps render and dispatch; they own no timers and read no files. */
export interface StepContext {
  data: ImportDataset;
  state: WizardState;
  dispatch: Dispatch<WizardAction>;
  /** Simulated data condition supplied by the (development) host. */
  preview: PreviewState;
  /** Returns the host to the normal condition (used by "Try again" / "Replace file"). */
  resetPreview: () => void;
  /** Polite screen-reader announcement (aria-live). */
  announce: (message: string) => void;
  /** Short toast message (shell). */
  notify: (message: string) => void;
  /** Focus the first element matching `selector` after the next render. */
  requestFocus: (selector: string) => void;
  reduced: boolean;
}
