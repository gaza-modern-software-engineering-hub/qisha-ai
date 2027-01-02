import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { TIcon } from '../../components/icons/TIcon';
import { useGov } from './context';
import { DrawerBody, drawerHeading } from './drawers';
import { DList, GIcon, g, tstyles } from './ui';

/**
 * Modal layers. The page behind is `inert`; Escape closes only the top layer; Tab cycles inside it.
 * Focus returns to the opener when a layer closes (done by the caller that owns the opener).
 */
const stack: HTMLElement[] = [];
const FOCUSABLE =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),summary,[tabindex]:not([tabindex="-1"])';

/** The page and every lower layer are inert while any layer is open; only the top layer is interactive. */
function syncInert() {
  const root = document.getElementById('root');
  if (stack.length) root?.setAttribute('inert', '');
  else root?.removeAttribute('inert');
  stack.forEach((layer, i) => {
    if (i < stack.length - 1) layer.setAttribute('inert', '');
    else layer.removeAttribute('inert');
  });
}

/**
 * Runs after `inert` is lifted, so focus() can succeed. If the opener was re-created while the layer was open,
 * fall back to the same review item, then to the page heading. A layer opened by deep link has no opener.
 */
function restoreFocus(back: HTMLElement | null, backItem: string | undefined) {
  if (!back || back === document.body) return;
  const item = backItem ? document.getElementById(backItem) : null;
  const target = back.isConnected
    ? back
    : (item?.querySelector<HTMLElement>('button, a') ??
      item ??
      document.querySelector<HTMLElement>('main h1'));
  if (target && !target.closest('[inert]')) target.focus();
}

function useModalLayer(ref: RefObject<HTMLElement | null>, onClose: () => void) {
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // Read before the page turns inert: this is what focus returns to when the layer closes.
    const back = document.activeElement as HTMLElement | null;
    const backItem = back?.closest('[id^="gv-i-"]')?.id;
    stack.push(el);
    syncInert();
    const onKey = (e: KeyboardEvent) => {
      if (stack[stack.length - 1] !== el) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (x) => x.offsetParent !== null || x === document.activeElement,
      );
      if (!items.length) return;
      const first = items[0]!;
      const last = items[items.length - 1]!;
      const a = document.activeElement as HTMLElement | null;
      const listed = !!a && items.includes(a);
      if (!el.contains(a)) {
        e.preventDefault();
        first.focus();
      } else if (!listed) {
        // Focus is on the dialog title or another non-tabbable element: step to the nearest end.
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      } else if (e.shiftKey && a === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && a === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      stack.splice(stack.indexOf(el), 1);
      syncInert();
      restoreFocus(back, backItem);
    };
  }, [ref]);
}

/** Side panel on wide screens, bottom sheet on narrow ones. Opened from the URL (`?dr=type:id`). */
export function DrawerHost() {
  const { drawer, closeDrawer, t } = useGov();
  if (!drawer) return null;
  return createPortal(
    <DrawerLayer
      key={drawer === 'invalid' ? 'invalid' : `${drawer.type}:${drawer.id}`}
      onClose={closeDrawer}
      t={t}
    />,
    document.body,
  );
}

function DrawerLayer({ onClose, t }: { onClose: () => void; t: (k: string) => string }) {
  const { drawer, lang } = useGov();
  const panel = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const tid = useId();
  useModalLayer(panel, onClose);
  useEffect(() => {
    title.current?.focus();
  }, []);
  const h = drawer && drawer !== 'invalid' ? drawerHeading(drawer.type, drawer.id, lang) : null;
  return (
    <div className={`${tstyles.root} ${g.root} ${g.dr}`} dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <div className={g.dscr} onClick={onClose} aria-hidden="true" />
      <div ref={panel} className={g.dp} role="dialog" aria-modal="true" aria-labelledby={tid}>
        <div className={g.dh}>
          <div>
            <h2 id={tid} ref={title} tabIndex={-1}>
              {h?.title ?? t('dr_inv_t')}
            </h2>
            {h ? <div className={g.ds}>{h.meta}</div> : null}
          </div>
          <button type="button" className={g.ib2} aria-label={t('dr_close')} onClick={onClose}>
            <TIcon name="close" />
          </button>
        </div>
        <div className={g.db}>
          {drawer && drawer !== 'invalid' ? (
            <DrawerBody type={drawer.type} id={drawer.id} />
          ) : (
            <DList rows={[[t('dr_inv_t'), t('dr_inv_s')]]} />
          )}
        </div>
      </div>
    </div>
  );
}

/** Confirm dialog for a simulated review action. Alert dialog: Escape cancels, focus returns to the opener. */
export function DecideHost() {
  const { ask } = useGov();
  if (!ask) return null;
  return createPortal(<DecideLayer key={`${ask.kind}:${ask.id}`} />, document.body);
}

function DecideLayer() {
  const { ask, setAsk, dispatch, t, lang, say } = useGov();
  const box = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLElement | null>(document.activeElement as HTMLElement | null);
  const [note, setNote] = useState('');
  const tid = useId();
  const did = useId();
  const nid = useId();
  const cancel = () => setAsk(null);
  useModalLayer(box, cancel);
  useEffect(() => {
    title.current?.focus();
  }, []);
  if (!ask) return null;
  const confirm = () => {
    dispatch({ type: 'decide', id: ask.id, d: ask.kind, note });
    say(t('dl_done', { id: ask.id }));
    // The same item can be rendered in the page and in a drawer: stay in the container the action came from.
    const scope: ParentNode = opener.current?.closest('[role="dialog"]') ?? document;
    setAsk(null);
    // The button that opened the dialog is replaced by the result, so focus goes to the page region of the item.
    window.setTimeout(() => {
      const el = opener.current;
      if (el && document.contains(el)) el.focus();
      else
        (
          scope.querySelector<HTMLElement>(`[data-undo="${ask.id}"]`) ??
          document.getElementById(`gv-i-${ask.id}`) ??
          document.querySelector<HTMLElement>('main h1')
        )?.focus();
    }, 0);
  };
  return (
    <div className={`${tstyles.root} ${g.root} ${g.scrim}`} dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <div
        ref={box}
        className={g.dlg}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={tid}
        aria-describedby={did}
      >
        <h2 id={tid} ref={title} tabIndex={-1}>
          {t(`dl_t_${ask.kind}`, { id: ask.id })}
        </h2>
        <p id={did}>{t('dl_b', { id: ask.id })}</p>
        <div className={g.f}>
          <label className={g.lb} htmlFor={nid}>
            {t('dl_note')}
          </label>
          <textarea
            id={nid}
            className={g.ta}
            value={note}
            maxLength={200}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
        <div className={g.acts}>
          <button type="button" className={`${tstyles.bt} ${tstyles.gh}`} onClick={cancel}>
            {t('cancel')}
          </button>
          <button type="button" className={`${tstyles.bt} ${tstyles.pr}`} onClick={confirm}>
            <GIcon name="flask" />
            {t('dl_go')}
          </button>
        </div>
      </div>
    </div>
  );
}

export type { ReactNode };
