/**
 * Route builders for the four Phase 06 views. PROPOSED, development previews only: no production routes
 * exist yet, so these point at the /dev/* previews. Swap the base when real routes are approved.
 */
export const TRAINING_PREVIEW_BASE = '/dev/training-preview';
export const paths = {
  programs: () => `${TRAINING_PREVIEW_BASE}/programs`,
  program: (id: string) => `${TRAINING_PREVIEW_BASE}/programs/${id}`,
  participants: () => `${TRAINING_PREVIEW_BASE}/participants`,
  participant: (id: string) => `${TRAINING_PREVIEW_BASE}/participants/${id}`,
};
