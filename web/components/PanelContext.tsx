"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";

import { LINK_ARRIVED, useLiveability } from "@/components/AppData";

export type Tab = "assistant" | "weights" | "area" | "shortlist" | "analyst";

/** The place last chosen in the search box, when it is not a small area itself. */
export interface Searched {
  name: string;
  /** The area whose card it opened: the neighbourhood of a town, a suburb or a village (#256),
   * the small area of a postcode district. For a council, a region or a nation, which open none,
   * its own code; null for a county, which has none */
  code: string | null;
  /** The small area in that neighbourhood that the place's own point is in */
  part?: string;
  /** The place is no larger than one small area (a village) */
  within: boolean;
}

interface PanelValue {
  tab: Tab;
  setTab: (tab: Tab) => void;
  /** The page's state holds one small area's code, and says nothing of what was asked for.
   * Whoever reads this must check that the code is still the one in view */
  searched: Searched | null;
  setSearched: (searched: Searched | null) => void;
  /** The small area (`code`) that the card of a council (`of`) shows, for the map to outline
   * inside it. For whoever reads this, too, `of` has to be the area in view */
  part: { of: string; code: string } | null;
  setPart: (part: { of: string; code: string } | null) => void;
}

const PanelCtx = createContext<PanelValue>({
  tab: "assistant", setTab: () => {}, searched: null, setSearched: () => {}, part: null, setPart: () => {},
});

/** What the header search and the side panel share: which tab is open, so that a search can
 * open an area's profile, and what was searched for, so that the profile can say so. Above
 * the pages: the map page is as it was left after a page of text (#371). */
export function PanelProvider({ children }: { children: React.ReactNode }) {
  const [tab, setTab] = useState<Tab>("assistant");
  const [searched, setSearched] = useState<Searched | null>(null);
  const [part, setPart] = useState<PanelValue["part"]>(null);

  // Selecting an area (on the map or from a list) opens its profile, unless chatting
  const selected = useLiveability().state.map.selected;
  // A shared link that names an area opens its profile on arrival
  const seenSelected = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (selected === seenSelected.current) return;
    const first = seenSelected.current === undefined;
    seenSelected.current = selected;
    if (selected && (first || tab !== "assistant")) setTab("area");
  }, [selected, tab, setTab]);
  // A link pasted into the open tab is an arrival too, whatever tab was open
  useEffect(() => {
    const onArrival = (e: Event) => {
      if ((e as CustomEvent<string | null>).detail) setTab("area");
    };
    window.addEventListener(LINK_ARRIVED, onArrival);
    return () => window.removeEventListener(LINK_ARRIVED, onArrival);
  }, [setTab]);

  return <PanelCtx.Provider value={{ tab, setTab, searched, setSearched, part, setPart }}>{children}</PanelCtx.Provider>;
}

export const usePanel = () => useContext(PanelCtx);
