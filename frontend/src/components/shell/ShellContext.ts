import { createContext, useContext } from 'react';

export interface ShellApi {
  /** Shows a short polite status message (toast). */
  notify: (message: string) => void;
}

export const ShellContext = createContext<ShellApi>({ notify: () => undefined });
export const useShell = () => useContext(ShellContext);
