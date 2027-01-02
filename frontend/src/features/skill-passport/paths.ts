/**
 * Development-preview routes for the Skill Passport (the module has no production route yet).
 * Proposed production shape: /skill-passport, /skill-passport/:participantRef[/profile|/evidence|/preview].
 */
export const SP_BASE = '/dev/skill-passport-preview';
export type SpView = 'overview' | 'passport' | 'profile' | 'evidence' | 'preview';

export const spPaths = {
  overview: () => SP_BASE,
  passport: (ref: string) => `${SP_BASE}/${encodeURIComponent(ref)}`,
  profile: (ref: string) => `${SP_BASE}/${encodeURIComponent(ref)}/profile`,
  evidence: (ref: string) => `${SP_BASE}/${encodeURIComponent(ref)}/evidence`,
  preview: (ref: string) => `${SP_BASE}/${encodeURIComponent(ref)}/preview`,
};

export const SP_VIEWS: SpView[] = ['overview', 'passport', 'profile', 'evidence', 'preview'];

/** The participant opened last. Tabs that need a participant fall back to it (preview stand-in for a selection). */
let lastRef = 'P-1002';
export const rememberRef = (ref: string) => {
  lastRef = ref;
};
export const recallRef = () => lastRef;

export function pathFor(view: SpView, ref: string): string {
  return view === 'overview' ? spPaths.overview() : spPaths[view](ref);
}

export function viewFromPath(pathname: string): SpView {
  const p = pathname.replace(/\/+$/, '');
  if (p === SP_BASE) return 'overview';
  const last = p.split('/').pop();
  if (last === 'profile' || last === 'evidence' || last === 'preview') return last;
  return 'passport';
}
