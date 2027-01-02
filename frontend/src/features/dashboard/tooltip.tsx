import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent,
  type PointerEvent,
  type ReactNode,
} from 'react';
import styles from './Dashboard.module.css';

interface TipState {
  owner: string;
  content: ReactNode;
  x: number;
  y: number;
}

interface TipApi {
  tipId: string;
  activeOwner: string | null;
  show: (owner: string, content: ReactNode, x: number, y: number) => void;
  hide: (owner?: string) => void;
}

const TipContext = createContext<TipApi | null>(null);

/**
 * One shared tooltip (role="tooltip") for all chart/KPI/row targets. It opens on pointer move and on
 * keyboard focus, closes on blur, pointer-out, Escape and scroll, and is linked to its target with
 * aria-describedby only while visible. It never carries information that is not also in a text alternative.
 */
export function TooltipProvider({ children }: { children: ReactNode }) {
  const tipId = useId();
  const ref = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<TipState | null>(null);

  const show = useCallback(
    (owner: string, content: ReactNode, x: number, y: number) => setTip({ owner, content, x, y }),
    [],
  );
  const hide = useCallback(
    (owner?: string) => setTip((t) => (owner && t && t.owner !== owner ? t : null)),
    [],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setTip(null);
    const onScroll = () => setTip(null);
    document.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll);
    };
  }, []);

  // Position near the pointer/target, flipping to stay inside the viewport.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!tip || !el) return;
    const { width, height } = el.getBoundingClientRect();
    let x = tip.x + 14;
    let y = tip.y - height - 14;
    if (x + width > window.innerWidth - 8) x = tip.x - width - 14;
    if (x < 8) x = 8;
    if (y < 8) y = tip.y + 18;
    el.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  }, [tip]);

  const api = useMemo<TipApi>(
    () => ({ tipId, activeOwner: tip?.owner ?? null, show, hide }),
    [tipId, tip?.owner, show, hide],
  );

  return (
    <TipContext.Provider value={api}>
      {children}
      <div
        id={tipId}
        ref={ref}
        role="tooltip"
        className={styles.tip}
        data-on={tip ? true : undefined}
        hidden={!tip}
      >
        {tip?.content}
      </div>
    </TipContext.Provider>
  );
}

/** Props to spread on a focusable chart/KPI/row element to give it a tooltip. */
export function useTipTarget(content: ReactNode) {
  const api = useContext(TipContext);
  const owner = useId();
  if (!api) return {};
  return {
    onPointerMove: (e: PointerEvent) => api.show(owner, content, e.clientX, e.clientY),
    onPointerDown: (e: PointerEvent) => api.show(owner, content, e.clientX, e.clientY),
    onPointerLeave: () => api.hide(owner),
    onFocus: (e: FocusEvent<Element>) => {
      const r = e.currentTarget.getBoundingClientRect();
      api.show(owner, content, r.left + r.width / 2, r.top + Math.min(40, r.height / 2));
    },
    onBlur: () => api.hide(owner),
    'aria-describedby': api.activeOwner === owner ? api.tipId : undefined,
  };
}

export function TipRow({ swatch, label, value }: { swatch?: string; label: string; value: ReactNode }) {
  return (
    <div className={styles.tipRow}>
      {swatch && <i className={`${styles.sw} ${styles[swatch]}`} />}
      <span>{label}</span>
      <b className={styles.num}>{value}</b>
    </div>
  );
}

export function TipBody({ title, rows, footer }: { title: string; rows?: ReactNode; footer?: ReactNode }) {
  return (
    <>
      <div className={styles.tipHead}>{title}</div>
      {rows}
      {footer && <div className={styles.tipFoot}>{footer}</div>}
    </>
  );
}
