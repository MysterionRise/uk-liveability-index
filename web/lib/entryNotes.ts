"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

/** Next.js keeps its notes on a page in the browser's history entry, and on Back it does
 * nothing with an entry that has none: the address changed and the page stayed. The browser
 * itself makes such an entry, for an address pasted into the open tab and for a link to a
 * heading. The entry is of the page that is open, so it gets that page's notes (#531).
 * What the page writes keeps the notes that are there (`writeHash`). */
export function useEntryNotes() {
  const path = usePathname();
  const notes = useRef<{ path: string; state: unknown } | null>(null);
  useEffect(() => {
    if (window.history.state) notes.current = { path: window.location.pathname, state: window.history.state };
  }, [path]);
  useEffect(() => {
    const fill = () => {
      const { state, path } = notes.current ?? {};
      if (window.history.state || path !== window.location.pathname) return;
      window.history.replaceState(state, "", window.location.href);
    };
    window.addEventListener("hashchange", fill);
    return () => window.removeEventListener("hashchange", fill);
  }, []);
}
