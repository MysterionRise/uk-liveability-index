/**
 * The shortlist this browser keeps (localStorage), read once when the page's state is
 * made and written whenever it changes, so an area saved before the Shortlist tab is
 * opened never overwrites the list saved last time.
 */
import { type ShortlistItem, cleanShortlist } from "./state";

export const SHORTLIST_KEY = "lix.shortlist";

export function readShortlist(): ShortlistItem[] {
  try {
    return cleanShortlist(JSON.parse(localStorage.getItem(SHORTLIST_KEY) ?? "[]"));
  } catch {
    return [];
  }
}

export function saveShortlist(items: ShortlistItem[]): void {
  try {
    localStorage.setItem(SHORTLIST_KEY, JSON.stringify(items));
  } catch {
    /* storage may be unavailable */
  }
}
