"use client";

import { useAgent } from "@copilotkit/react-core/v2";
import { type ReactNode, createContext, useCallback, useContext, useMemo, useState, useSyncExternalStore } from "react";

import { FoldCtx } from "@/components/ui";
import { foldedCalls } from "@/lib/folds";

const FoldedCalls = createContext("");

/** Around the chat: tells its cards which of them are a line each. The cards can't ask the
 * agent themselves, as with `Answering`. */
export function FoldedCards({ children }: { children: ReactNode }) {
  const { agent } = useAgent({ updates: [] });
  const calls = useSyncExternalStore(
    useCallback((changed) => agent.subscribe({ onMessagesChanged: changed }).unsubscribe, [agent]),
    () => foldedCalls(agent.messages).join(),
    () => "",
  );
  return <FoldedCalls value={calls}>{children}</FoldedCalls>;
}

/** Around a card of the chat. One that the visitor is using when the reply's words come is not
 * taken from them: it stays open, and can be folded. */
export function Foldable({ call, children }: { call: string; children: ReactNode }) {
  const folds = useContext(FoldedCalls).split(",").includes(call);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? !folds;
  const fold = useMemo(() => (folds ? { open, turn: () => setChosen(!open) } : null), [folds, open]);
  const used = folds ? undefined : () => setChosen(true);
  return (
    <div className="contents" onClick={used} onFocus={used}>
      <FoldCtx value={fold}>{children}</FoldCtx>
    </div>
  );
}
