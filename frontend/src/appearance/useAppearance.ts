import { useSyncExternalStore } from 'react';
import {
  getAppearanceSnapshot,
  setAppearancePreference,
  subscribeAppearance,
  type AppearancePreference,
  type ResolvedTheme,
} from './appearance';

export function useAppearance(): {
  preference: AppearancePreference;
  resolved: ResolvedTheme;
  setPreference: (p: AppearancePreference) => void;
} {
  const snap = useSyncExternalStore(subscribeAppearance, getAppearanceSnapshot, getAppearanceSnapshot);
  return { preference: snap.preference, resolved: snap.resolved, setPreference: setAppearancePreference };
}
