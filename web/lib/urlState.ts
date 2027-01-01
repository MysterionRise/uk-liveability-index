/**
 * Shareable views: preset, weight overrides, indicator multipliers, the profile's name,
 * map layer and selected area in the URL hash. The profile's description and rationale
 * never enter a link: the name is enough to label the weights it carries.
 */
import type { LiveabilityState as WireState } from "./contracts.gen";
import { MAX_PROFILE_NAME, type LiveabilityState, cleanLayer, cleanOpenedFor, cleanPreset, cleanSelected, cleanWeights, oneLine } from "./state";

interface HashState {
  p?: string;
  w?: Record<string, number>;
  /** indicator multipliers */
  i?: Record<string, number>;
  /** the name of the profile the weights come from */
  n?: string;
  l?: string;
  s?: string;
  /** the place that the selected neighbourhood was opened for (its id): its card leads to the
   * small area that has the place's centre */
  o?: string;
  /** compare against: "nation" or "urban_rural" (1 is the old urban/rural flag) */
  c?: 1 | "nation" | "urban_rural";
  /** the interface language the link was made in (absent for English) */
  g?: string;
}

const some = (o?: Record<string, number>) => o && Object.keys(o).length > 0;

/** The shareable part of the state as the hash text (without the "#"). */
export function encodeHash(state: LiveabilityState): string {
  const h: HashState = {
    p: state.preset,
    ...(some(state.theme_weights) ? { w: state.theme_weights } : {}),
    ...(some(state.indicator_weights) ? { i: state.indicator_weights } : {}),
    ...(state.profile?.name ? { n: state.profile.name } : {}),
    ...(state.map.layer !== "overall" ? { l: state.map.layer } : {}),
    ...(state.map.selected ? { s: state.map.selected } : {}),
    ...(state.map.selected && state.map.selected_for?.code === state.map.selected ? { o: state.map.selected_for.place } : {}),
    ...(state.compare_within !== "uk" ? { c: state.compare_within } : {}),
    ...(state.locale && state.locale !== "en" ? { g: state.locale } : {}),
  };
  return encodeURIComponent(JSON.stringify(h));
}

/** The state a hash describes; nothing for an empty or unreadable one. The manifest is not
 * there yet when the page opens, so this keeps what is written as an id, a number or a
 * name, and `normaliseState` what the manifest knows once it is. */
export function decodeHash(hash: string): Partial<WireState> {
  const hashText = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!hashText) return {};
  try {
    const h: HashState = JSON.parse(decodeURIComponent(hashText));
    if (!h || typeof h !== "object" || Array.isArray(h)) return {};
    // A link is data from anywhere: every field is checked for type and range before it
    // reaches the page (a number as the layer, a nested object as a weight)
    const w = cleanWeights(h.w);
    const i = cleanWeights(h.i);
    const name = oneLine(h.n, MAX_PROFILE_NAME);
    return {
      ...(typeof h.p === "string" ? { preset: cleanPreset(h.p) } : {}),
      ...(some(w) ? { theme_weights: w } : {}),
      ...(some(i) ? { indicator_weights: i } : {}),
      ...(name ? { profile: { name, description: "", rationale: "" } } : {}),
      ...(h.c === 1 || h.c === "urban_rural"
        ? { compare_within: "urban_rural" as const, compare_within_urban_rural: true }
        : h.c === "nation"
          ? { compare_within: "nation" as const }
          : {}),
      map: {
        bbox: null,
        layer: cleanLayer(h.l),
        highlighted: [],
        selected: cleanSelected(h.s),
        selected_for: cleanOpenedFor({ code: h.s, place: h.o }),
        pois: [],
      },
    };
  } catch {
    return {};
  }
}

/** The interface language a link was made in ("cy"), if it says; nothing otherwise. */
export function hashLocale(hash: string): string | null {
  const hashText = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!hashText) return null;
  try {
    const h = JSON.parse(decodeURIComponent(hashText));
    return h && typeof h === "object" && typeof h.g === "string" && /^[a-z]{2,3}$/.test(h.g) ? h.g : null;
  } catch {
    return null;
  }
}

export function readHash(): Partial<WireState> {
  if (typeof window === "undefined") return {};
  return decodeHash(window.location.hash);
}

export function writeHash(encoded: string): void {
  const next = `#${encoded}`;
  // With what Next.js keeps in the entry: without it, Back changed the address and left the page
  // as it was (#523). The first view is written before Next.js watches over that itself
  if (window.location.hash !== next) window.history.replaceState(window.history.state, "", next);
}
