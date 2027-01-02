import type { IconName } from './icons';

export type NavId =
  | 'overview'
  | 'import'
  | 'programs'
  | 'participants'
  | 'assessments'
  | 'analytics'
  | 'ai'
  | 'passport'
  | 'reports'
  | 'governance';

export interface NavigationItemConfig {
  id: NavId;
  icon: IconName;
  /** Whether a destination screen exists. Unavailable entries stay focusable but are announced as unavailable. */
  available: boolean;
}

export interface NavigationGroupConfig {
  id: 'workspace' | 'intelligence' | 'administration';
  items: NavigationItemConfig[];
}

/**
 * Approved grouping (handoff §8). Destinations, routes and visibility rules are intentionally undefined:
 * only Overview is marked available, everything else is unavailable until requirements are confirmed.
 */
export const NAVIGATION: NavigationGroupConfig[] = [
  {
    id: 'workspace',
    items: [
      { id: 'overview', icon: 'overview', available: true },
      { id: 'import', icon: 'import', available: false },
      { id: 'programs', icon: 'programs', available: false },
      { id: 'participants', icon: 'participants', available: false },
      { id: 'assessments', icon: 'assessments', available: false },
    ],
  },
  {
    id: 'intelligence',
    items: [
      { id: 'analytics', icon: 'analytics', available: false },
      { id: 'ai', icon: 'ai', available: false },
      { id: 'passport', icon: 'passport', available: false },
    ],
  },
  {
    id: 'administration',
    items: [
      { id: 'reports', icon: 'reports', available: false },
      { id: 'governance', icon: 'governance', available: false },
    ],
  },
];
