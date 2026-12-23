"use client";

import { createContext, useContext, useState } from "react";

export type Tab = "assistant" | "weights" | "area" | "shortlist" | "analyst";

/** The place last chosen in the search box, when it is not a small area itself. */
export interface Searched {
  name: string;
  /** The small area whose card it opened, or for a council, a neighbourhood, a region or a
   * nation, which open none, its own code */
  code: string;
  /** The place is no larger than the small area it opened (a village) */
  within: boolean;
}

interface PanelValue {
  tab: Tab;
  setTab: (tab: Tab) => void;
  /** The page's state holds one small area's code, and says nothing of what was asked for.
   * Whoever reads this must check that the code is still the one in view */
  searched: Searched | null;
  setSearched: (searched: Searched | null) => void;
}

const PanelCtx = createContext<PanelValue>({ tab: "assistant", setTab: () => {}, searched: null, setSearched: () => {} });

/** What the header search and the side panel share: which tab is open, so that a search can
 * open an area's profile, and what was searched for, so that the profile can say so. */
export function PanelProvider({ children }: { children: React.ReactNode }) {
  const [tab, setTab] = useState<Tab>("assistant");
  const [searched, setSearched] = useState<Searched | null>(null);
  return <PanelCtx.Provider value={{ tab, setTab, searched, setSearched }}>{children}</PanelCtx.Provider>;
}

export const usePanel = () => useContext(PanelCtx);
