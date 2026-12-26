import { useEffect, type RefObject } from 'react';

/**
 * Pointer parallax for the analytics cards (--px/--py on `scope`) and the glare on the
 * panel (--mx/--my). Not attached at all when `enabled` is false (reduced motion).
 * Updates are rAF-throttled; every listener and frame is released on cleanup.
 */
export function usePointerEffects(
  scope: RefObject<HTMLElement | null>,
  panel: RefObject<HTMLElement | null>,
  enabled: boolean,
): void {
  useEffect(() => {
    const root = scope.current;
    const panelEl = panel.current;
    if (!enabled || !root) return;
    let frame = 0;
    let pending: { x: number; y: number } | null = null;

    const flush = () => {
      frame = 0;
      if (pending) {
        root.style.setProperty('--px', pending.x.toFixed(3));
        root.style.setProperty('--py', pending.y.toFixed(3));
        pending = null;
      }
    };
    const onMove = (e: MouseEvent) => {
      pending = { x: e.clientX / window.innerWidth - 0.5, y: e.clientY / window.innerHeight - 0.5 };
      if (!frame) frame = window.requestAnimationFrame(flush);
    };
    const onPanelMove = (e: MouseEvent) => {
      if (!panelEl) return;
      const r = panelEl.getBoundingClientRect();
      panelEl.style.setProperty('--mx', `${e.clientX - r.left}px`);
      panelEl.style.setProperty('--my', `${e.clientY - r.top}px`);
    };

    window.addEventListener('mousemove', onMove);
    panelEl?.addEventListener('mousemove', onPanelMove);
    return () => {
      window.removeEventListener('mousemove', onMove);
      panelEl?.removeEventListener('mousemove', onPanelMove);
      if (frame) window.cancelAnimationFrame(frame);
      root.style.removeProperty('--px');
      root.style.removeProperty('--py');
      panelEl?.style.removeProperty('--mx');
      panelEl?.style.removeProperty('--my');
    };
  }, [scope, panel, enabled]);
}
