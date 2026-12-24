import { createContext, useContext, useEffect, useRef, type RefObject } from 'react';
import { useLocation } from 'react-router';

/** Key of the location the document was loaded with; provided by the root route. */
export const FirstLocationKey = createContext<string | null>(null);

/**
 * Attach to the page's h1 (tabIndex -1). Focus moves there when the page opens through client-side
 * navigation, which otherwise leaves focus on a removed element. The first load is left to the browser.
 */
export function useTransitionFocus(): RefObject<HTMLHeadingElement | null> {
  const heading = useRef<HTMLHeadingElement>(null);
  const first = useContext(FirstLocationKey);
  const { key } = useLocation();
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    if (key !== first) heading.current?.focus();
  }, [key, first]);
  return heading;
}
