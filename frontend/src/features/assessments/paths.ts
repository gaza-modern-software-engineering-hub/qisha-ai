/**
 * Route builders for the five Phase 07 views. PROPOSED, development previews only: no production routes
 * exist yet, so these point at the /dev/* previews. Swap the base when real routes are approved.
 */
export const ASSESSMENTS_PREVIEW_BASE = '/dev/assessments-preview';
export const paths = {
  overview: () => ASSESSMENTS_PREVIEW_BASE,
  record: (id: string) => `${ASSESSMENTS_PREVIEW_BASE}/records/${id}`,
  history: (participantRef: string) => `${ASSESSMENTS_PREVIEW_BASE}/history/${participantRef}`,
  compare: (participantRef: string, programId: string) =>
    `${ASSESSMENTS_PREVIEW_BASE}/compare/${participantRef}/${programId}`,
  skills: () => `${ASSESSMENTS_PREVIEW_BASE}/skills`,
};
