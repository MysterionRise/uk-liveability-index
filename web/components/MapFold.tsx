"use client";

import { useAgent } from "@copilotkit/react-core/v2";
import { useTranslations } from "next-intl";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { LINK_ARRIVED, MAP_ASKED, useLiveability } from "@/components/AppData";
import { useWelcomed } from "@/components/Onboarding";
import { usePanel } from "@/components/PanelContext";

interface Fold {
  /** The conversation has the map's room, on a phone (below 768 px of width, or 500 of height) */
  folded: boolean;
  /** The assistant has sent the map somewhere since it was last on show */
  moved: boolean;
  /** The number of the question that the map last went away for */
  foldedFor: number;
  /** Brings the map back, or folds it again */
  turn: () => void;
}

const FoldCtx = createContext<Fold>({ folded: false, moved: false, foldedFor: 0, turn: () => {} });

export const useMapFold = () => useContext(FoldCtx);

/**
 * On a phone the map takes nearly half of the height, and what the header, the tabs and the
 * chat's box left was too low for a line of an answer (#512), as it was beside the map on a
 * larger phone on its side (#568). So the map folds away while the
 * Assistant tab shows a conversation. It comes back with the button, with another tab, and
 * with whatever the visitor does to see a place on it: a search, a row of a ranking, a link.
 * That holds until the next question, or until the visitor comes back to the tab.
 *
 * Whether the page is a phone's is for the stylesheet to say (`useFoldedMap`): this only says
 * whether the map would be folded there.
 */
export function MapFoldProvider({ children }: { children: React.ReactNode }) {
  const { agent } = useAgent({ updates: [] });
  const { tab } = usePanel();
  const { bbox } = useLiveability().state.map;
  const questions = useSyncExternalStore(
    useCallback((changed) => agent.subscribe({ onMessagesChanged: changed }).unsubscribe, [agent]),
    () => agent.messages.filter(({ role }) => role === "user").length,
    () => 0,
  );
  // The welcome card lies on the map and keeps the Tab key: it must not go out of sight
  const welcomed = useWelcomed();
  const reading = tab === "assistant" && questions > 0 && welcomed;

  const visit = `${tab} ${questions}`;
  const [kept, setKept] = useState({ visit, shown: false });
  if (kept.visit !== visit) setKept({ visit, shown: false });
  const folded = reading && !(kept.visit === visit && kept.shown);
  // Not each time that the visitor folds it, and not for a question asked while it is away
  const [last, setLast] = useState({ folded, questions: 0 });
  if (last.folded !== folded) setLast({ folded, questions: folded ? questions : last.questions });
  const foldedFor = last.questions;
  useEffect(() => {
    const show = () => setKept((k) => (k.shown ? k : { ...k, shown: true }));
    for (const asked of [LINK_ARRIVED, MAP_ASKED]) window.addEventListener(asked, show);
    return () => {
      for (const asked of [LINK_ARRIVED, MAP_ASKED]) window.removeEventListener(asked, show);
    };
  }, []);

  // By the box itself, as the map does: the same place asked for again is a new box
  const [seen, setSeen] = useState(bbox);
  if (!folded && seen !== bbox) setSeen(bbox);
  const moved = folded && bbox !== null && bbox !== seen;

  const turn = useCallback(() => setKept((k) => ({ ...k, shown: !k.shown })), []);
  const value = useMemo(() => ({ folded, moved, foldedFor, turn }), [folded, moved, foldedFor, turn]);
  return <FoldCtx.Provider value={value}>{children}</FoldCtx.Provider>;
}

/** The classes of the page's two parts, of the map's and of the header's, while the map is
 * folded. The map keeps its height and its place, out of sight and out of the way: it need not
 * load again, and where the assistant sends it, it flies as if it were on show. The title goes
 * with it, for a screen reader alone: in Gaelic, or in a wide or large font, it takes three rows
 * of a small phone, and an answer had two lines left. On a phone on its side the whole header
 * goes: an answer had no line there at all. From 768 px of width the panel takes the map's
 * column. All of the place that the map was sent to is on it when it comes back: out of sight it
 * is about as high as what stands around it will leave it, on a low phone less than 45%. */
export function useFoldedMap(): { parts: string; map: string; header: string; title: string } {
  return useMapFold().folded
    ? {
        parts: "max-md:grid-rows-1 turned:grid-cols-[minmax(0,1fr)]",
        map: "max-md:invisible max-md:absolute max-md:inset-x-0 max-md:top-0 max-md:h-[clamp(5rem,100dvh-23rem,45dvh)] md:turned:invisible md:turned:absolute md:turned:left-0 md:turned:top-0 md:turned:h-[calc(100dvh-5.5rem)] md:turned:w-[calc(100%-440px)]",
        header: "turned:hidden",
        title: "max-md:sr-only",
      }
    : { parts: "", map: "", header: "", title: "" };
}

/** Brings the map back, and says when an answer has moved it out of the visitor's sight. */
export function MapFoldButton() {
  const { folded, moved, turn } = useMapFold();
  const t = useTranslations("SidePanel");
  return (
    <div className="flex flex-wrap items-center gap-x-1.5 md:not-turned:hidden">
      {/* There before its words are: a screen reader is told of a change */}
      <span role="status" data-testid="map-moved">
        {moved && t("mapMoved")}
      </span>
      <button
        data-testid="map-fold"
        aria-expanded={!folded}
        aria-controls="map-column"
        onClick={turn}
        className="py-1 font-medium text-[var(--text-primary)] underline underline-offset-2"
      >
        {t(folded ? "showMap" : "hideMap")}
      </button>
    </div>
  );
}
