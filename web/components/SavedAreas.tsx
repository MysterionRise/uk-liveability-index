"use client";

import { useTranslations } from "next-intl";
import { createContext, useContext, useEffect, useRef, useState } from "react";

import { useLiveability } from "@/components/AppData";
import { type Tab, usePanel } from "@/components/PanelContext";
import { MAX_SHORTLIST, type ShortlistItem } from "@/lib/state";

// How long a removed area can be put back, ms
const UNDO_FOR = 8000;
// How long the words for a screen reader are away before they are said again, ms
const TOLD_AFTER = 100;

interface SavedValue {
  /** Saves an area, or takes it out again */
  toggle: (item: ShortlistItem) => void;
  /** What was taken out in the Shortlist, and the place in the list that it had: it leaves a
   * line there for a while that puts it back */
  removed: { item: ShortlistItem; at: number }[];
  /** The one that a screen reader is told of, until it is back in the list or its line is gone */
  told: ShortlistItem | null;
  remove: (item: ShortlistItem, at: number) => void;
  /** Whether there was room for it */
  putBack: (item: ShortlistItem, at: number) => boolean;
  /** An area was not saved, on the tab that is open, because the list has as many as it holds */
  full: boolean;
  /** How often that has happened */
  refusals: number;
}

const SavedCtx = createContext<SavedValue>({
  toggle: () => {}, removed: [], told: null, remove: () => {}, putBack: () => false, full: false, refusals: 0,
});

/** What takes the focus of a row that goes: the area after it, or before it, or the tab. */
export function neighbour(row: Element | null): HTMLElement | null {
  for (const side of ["nextElementSibling", "previousElementSibling"] as const) {
    for (let at = row?.[side]; at; at = at[side]) if (!at.matches("[data-removed]")) return at.querySelector("button");
  }
  return document.getElementById("tab-shortlist");
}

/** What the places that save an area share with the Shortlist. A full list lost the newest one
 * without a word; and the seconds in which a removed area can be put back go on while another
 * tab is open (#601). */
export function SavedAreasProvider({ children }: { children: React.ReactNode }) {
  const { state, update } = useLiveability();
  const { tab } = usePanel();
  const [removed, setRemoved] = useState<SavedValue["removed"]>([]);
  const [told, setTold] = useState<ShortlistItem | null>(null);
  const [fullOn, setFullOn] = useState<Tab | null>(null);
  const [refusals, setRefusals] = useState(0);
  const refuse = () => {
    setFullOn(tab);
    setRefusals((n) => n + 1);
  };
  const room = state.shortlist.length < MAX_SHORTLIST;
  if (fullOn && (fullOn !== tab || room)) setFullOn(null);

  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  useEffect(() => {
    const running = timers.current;
    return () => running.forEach((timer) => clearTimeout(timer));
  }, []);
  const stop = (code: string) => {
    clearTimeout(timers.current.get(code));
    timers.current.delete(code);
  };
  // Its line is gone, and the lines after it are one place further up
  const over = (code: string) => {
    const line = document.activeElement?.closest<HTMLElement>("[data-removed]");
    if (line?.dataset.removed === code) neighbour(line)?.focus();
    timers.current.delete(code);
    setTold((item) => (item?.code === code ? null : item));
    setRemoved((was) => {
      const at = was.find((r) => r.item.code === code)?.at ?? 0;
      return was.filter((r) => r.item.code !== code).map((r) => (r.at > at ? { ...r, at: r.at - 1 } : r));
    });
  };

  const value: SavedValue = {
    removed,
    told,
    full: fullOn !== null,
    refusals,
    toggle: (item) => {
      const saved = ({ code }: ShortlistItem) => code === item.code;
      if (!room && !state.shortlist.some(saved)) return refuse();
      update((s) => ({
        ...s,
        shortlist: s.shortlist.some(saved) ? s.shortlist.filter((i) => !saved(i)) : [...s.shortlist, item],
      }));
    },
    remove: (item, at) => {
      stop(item.code);
      timers.current.set(item.code, setTimeout(() => over(item.code), UNDO_FOR));
      setRemoved((was) => [...was.filter((r) => r.item.code !== item.code), { item, at }]);
      setTold(item);
      update((s) => ({ ...s, shortlist: s.shortlist.filter((i) => i.code !== item.code) }));
    },
    putBack: (item, at) => {
      if (!room) {
        refuse();
        return false;
      }
      stop(item.code);
      setRemoved((was) => was.filter((r) => r.item.code !== item.code));
      setTold(null);
      update((s) => ({ ...s, shortlist: [...s.shortlist.slice(0, at), item, ...s.shortlist.slice(at)] }));
      return true;
    },
  };
  return <SavedCtx.Provider value={value}>{children}</SavedCtx.Provider>;
}

export const useSavedAreas = () => useContext(SavedCtx);

/** That the Shortlist is full, once an area could not be saved, and the way to it. */
export function ShortlistFull() {
  const { full } = useSavedAreas();
  const { tab, setTab } = usePanel();
  const t = useTranslations("Shortlist");
  if (!full) return null;
  return (
    <p className="border-b border-[var(--border)] px-3 py-2 text-xs text-[var(--text-secondary)]">
      {t("full", { max: MAX_SHORTLIST })}
      {tab !== "shortlist" && (
        <>
          {" "}
          <button
            type="button"
            className="min-h-6 text-[var(--text-primary)] underline pointer-coarse:min-h-11"
            onClick={() => {
              setTab("shortlist");
              // The button goes with its line
              document.getElementById("tab-shortlist")?.focus();
            }}
          >
            {t("openList")}
          </button>
        </>
      )}
    </p>
  );
}

/** The same for a screen reader, which is told of a change: the line stays where it is for a
 * second refused "Save", and these words go and come back a moment later (#630). */
export function ShortlistFullTold() {
  const { full, refusals } = useSavedAreas();
  const t = useTranslations("Shortlist");
  const [told, setTold] = useState(0);
  useEffect(() => {
    if (!full) return;
    const timer = setTimeout(() => setTold(refusals), TOLD_AFTER);
    return () => clearTimeout(timer);
  }, [full, refusals]);
  return (
    <span role="status" data-testid="shortlist-full-told" className="sr-only">
      {full && told === refusals && t("full", { max: MAX_SHORTLIST })}
    </span>
  );
}
