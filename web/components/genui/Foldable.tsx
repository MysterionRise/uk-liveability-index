"use client";

import { useAgent } from "@copilotkit/react-core/v2";
import { type KeyboardEvent, type MouseEvent, type PointerEvent, type ReactNode, createContext, useCallback, useContext, useMemo, useState, useSyncExternalStore } from "react";

import { FoldCtx } from "@/components/ui";
import { foldsOf } from "@/lib/folds";

const FoldedCalls = createContext("");
const Hold = createContext(() => {});

const SCROLL_KEYS = ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "];

/** Around the chat: tells its cards which of them are a line each. The cards can't ask the
 * agent themselves, as with `Answering`. Once the visitor has scrolled since their question,
 * nothing more folds until the next one (#407). The chat scrolls by itself too, to bring a
 * question to the top, so it is the wheel, the finger, the keys and the bar that count. */
export function FoldedCards({ children }: { children: ReactNode }) {
  const { agent } = useAgent({ updates: [] });
  const folds = useMemo(() => foldsOf(() => agent.messages), [agent]);
  const calls = useSyncExternalStore(
    useCallback((changed) => agent.subscribe({ onMessagesChanged: changed }).unsubscribe, [agent]),
    () => folds.now().join(),
    () => "",
  );
  const { hold } = folds;
  const byKey = ({ key, target }: KeyboardEvent) => {
    if (SCROLL_KEYS.includes(key) && !(target instanceof HTMLTextAreaElement)) hold();
  };
  // The bar has no element of its own: a press on it is one on what it scrolls. The box for the
  // next question can scroll too, and a click there is no reading
  const byBar = ({ target }: PointerEvent) => {
    if (target instanceof HTMLTextAreaElement) return;
    if (target instanceof Element && /auto|scroll/.test(getComputedStyle(target).overflowY)) hold();
  };
  const toTheEnd = ({ target }: MouseEvent) => {
    if (target instanceof Element && target.closest('[data-testid="copilot-scroll-to-bottom"]')) hold();
  };
  return (
    <Hold value={hold}>
      <FoldedCalls value={calls}>
        <div className="contents" onWheel={hold} onTouchMove={hold} onKeyDown={byKey} onPointerDown={byBar} onClick={toTheEnd}>
          {children}
        </div>
      </FoldedCalls>
    </Hold>
  );
}

/** Around a card of the chat. One that the visitor is using when the reply's words come is not
 * taken from them: it stays open and where it is, and can be folded once the others are. */
export function Foldable({ call, children }: { call: string; children: ReactNode }) {
  const folds = useContext(FoldedCalls).split(",").includes(call);
  const hold = useContext(Hold);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? !folds;
  const fold = useMemo(() => (folds ? { open, turn: () => setChosen(!open) } : null), [folds, open]);
  const used = folds
    ? undefined
    : () => {
        setChosen(true);
        hold();
      };
  return (
    <div className="contents" onClick={used} onFocus={used}>
      <FoldCtx value={fold}>{children}</FoldCtx>
    </div>
  );
}
