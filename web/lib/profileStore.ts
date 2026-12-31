/**
 * The generated profile this browser keeps (localStorage "lix.profile"): the weights
 * as generated, the sliders since (so a reload keeps the tweaks and Reset undoes them),
 * the description and rationale the page shows, and the budget in the description. The
 * assistant only ever sees the name, description, rationale and budget, through the shared
 * state.
 */
import { useSyncExternalStore } from "react";

import type { Condition, ProfileRef, WeightProfile } from "./contracts.gen";
import type { Manifest } from "./data";
import {
  MAX_DESCRIPTION,
  MAX_PROFILE_NAME,
  MAX_RATIONALE,
  type LiveabilityState,
  cleanBudget,
  cleanPreset,
  cleanWeights,
  knownMeasures,
  knownThemes,
  oneLine,
} from "./state";

export const KEY = "lix.profile";
/** The preset picker's value while a profile is active */
export const PROFILE_OPTION = "__profile__";

export interface SavedProfile {
  name: string;
  description: string;
  rationale: string;
  engine?: "model" | "rules";
  preset: string;
  /** Overrides as generated */
  theme_weights: Record<string, number>;
  /** Multipliers as generated */
  indicator_weights: Record<string, number>;
  /** The sliders since, when they differ from the generated ones */
  tweaks?: { theme_weights: Record<string, number>; indicator_weights: Record<string, number> };
  /** The budget that every list is held to; none left when the reader took it off, and not
   * there in a profile that was saved before v0.8.0 */
  conditions?: Condition[];
}

const listeners = new Set<() => void>();
let cachedRaw: string | null | undefined;
let cached: SavedProfile | null = null;

/** A profile with only values the page knows, by the rules the page's state follows
 * (`normaliseState`); null for what is no profile. */
export function cleanProfile(p: unknown, manifest?: Manifest | null): SavedProfile | null {
  const from = (p && typeof p === "object" ? p : {}) as Partial<Record<keyof SavedProfile, unknown>>;
  const name = oneLine(from.name, MAX_PROFILE_NAME);
  if (!name) return null;
  // In the sliders' range, as the address gives them back on a reload: until v0.7.3 the
  // assistant could save a weight of 4, and the page then took the reader's own profile
  // for somebody else's
  const weights = (v: Partial<Record<"theme_weights" | "indicator_weights", unknown>>) => ({
    theme_weights: cleanWeights(v.theme_weights, knownThemes(manifest)),
    indicator_weights: cleanWeights(v.indicator_weights, knownMeasures(manifest)),
  });
  const kept: SavedProfile = {
    name,
    description: oneLine(from.description, MAX_DESCRIPTION),
    rationale: oneLine(from.rationale, MAX_RATIONALE),
    engine: from.engine === "model" || from.engine === "rules" ? from.engine : undefined,
    preset: cleanPreset(from.preset, manifest),
    ...weights(from),
    ...budgetOf(from, manifest),
  };
  return from.tweaks && typeof from.tweaks === "object" ? { ...kept, tweaks: weights(from.tweaks) } : kept;
}

/** The budget to keep with a profile, where it has one or has had one taken off. */
function budgetOf(p: { conditions?: unknown }, manifest?: Manifest | null): Pick<SavedProfile, "conditions"> {
  const conditions = cleanBudget(p.conditions, manifest);
  return conditions ? { conditions: conditions.map(({ measure, at_most }) => ({ measure, at_most })) } : {};
}

function parse(raw: string | null): SavedProfile | null {
  if (!raw) return null;
  try {
    return cleanProfile(JSON.parse(raw));
  } catch {
    return null;
  }
}

/** The saved profile, the same object until the storage changes. */
export function readSavedProfile(): SavedProfile | null {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(KEY);
  } catch {
    return null;
  }
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cached = parse(raw);
  }
  return cached;
}

/** Keep a profile (or forget it with null) and tell the hooks, unless it is the one the
 * browser has, to the letter. */
export function saveProfile(profile: SavedProfile | null): void {
  const text = profile && JSON.stringify(profile);
  try {
    if (text === localStorage.getItem(KEY)) return;
    if (text) localStorage.setItem(KEY, text);
    else localStorage.removeItem(KEY);
  } catch {
    /* storage blocked: the profile lives in the page state for this visit */
  }
  listeners.forEach((l) => l());
}

export function useSavedProfile(): SavedProfile | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    readSavedProfile,
    () => null,
  );
}

const sameWeights = (a: Record<string, number>, b: Record<string, number>) =>
  JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());

/** What a freshly generated profile becomes in storage. */
export function savedFromProfile(p: WeightProfile, description: string): SavedProfile {
  return {
    name: oneLine(p.name, MAX_PROFILE_NAME),
    description: oneLine(description, MAX_DESCRIPTION),
    rationale: oneLine(p.rationale, MAX_RATIONALE),
    engine: p.engine,
    preset: p.preset,
    theme_weights: { ...(p.theme_weights ?? {}) },
    indicator_weights: { ...(p.indicator_weights ?? {}) },
    ...budgetOf(p),
  };
}

/** The part of the page state a saved profile sets: its base preset, the sliders as last
 * left (or as generated), and the profile the assistant is told about. */
export function profileState(saved: SavedProfile): Pick<LiveabilityState, "preset" | "theme_weights" | "indicator_weights" | "profile"> {
  const current = saved.tweaks ?? saved;
  return {
    preset: saved.preset,
    theme_weights: { ...current.theme_weights },
    indicator_weights: { ...current.indicator_weights },
    profile: { name: saved.name, description: saved.description, rationale: saved.rationale, ...budgetOf(saved) },
  };
}

/** Whether the sliders have moved from what the profile generated. */
export function isTweaked(saved: SavedProfile, s: Pick<LiveabilityState, "theme_weights" | "indicator_weights">): boolean {
  return !sameWeights(saved.theme_weights, s.theme_weights) || !sameWeights(saved.indicator_weights, s.indicator_weights);
}

/** Whether the state shows this saved profile as it was last left: the name and the weights. */
function isOwn(s: LiveabilityState, saved: SavedProfile | null): saved is SavedProfile {
  if (!saved || !s.profile || saved.name !== s.profile.name || saved.preset !== s.preset) return false;
  return !isTweaked({ ...saved, ...saved.tweaks }, s);
}

/**
 * A state that came in the page's address, and the profile it brought when that is somebody
 * else's (#341): `link` is shown and never saved unless the reader keeps it. The reader's
 * own reload comes through the address too, with the name and the weights alone, so a
 * profile that matches the saved copy is theirs and gets its description back. The page
 * holds `link` beside the shared state, not in it: the assistant sends that state back
 * whole and would drop a field it does not know.
 */
export function fromLink(s: LiveabilityState, saved: SavedProfile | null): { state: LiveabilityState; link: SavedProfile | null } {
  if (!s.profile) return { state: s, link: null };
  if (isOwn(s, saved)) return { state: { ...s, profile: profileState(saved).profile }, link: null };
  return { state: s, link: savedFromState(s, null) };
}

/** Whether the active profile is the one a link brought. One built here since, by the box
 * or the assistant, has a description or a sentence, which a link never carries. */
export function isLinked(s: Pick<LiveabilityState, "profile">, link: SavedProfile | null): link is SavedProfile {
  return !!link && s.profile?.name === link.name && !s.profile.description && !s.profile.rationale;
}

/** Whether the active profile is the saved one, whatever its sliders say. */
const isSaved = (active: ProfileRef, saved: SavedProfile): boolean =>
  saved.name === active.name && (!active.rationale || active.rationale === saved.rationale);

/**
 * The state as this browser keeps it. A saved profile can hold a weight that this data pack
 * has no theme or measure for: the page neither shows it nor sends it to the assistant, but
 * it stays in the saved copy, and in the address by which a reload knows that copy, for the
 * pack that has it.
 */
export function asKept(s: LiveabilityState, saved: SavedProfile | null, link: SavedProfile | null, manifest: Manifest | null): LiveabilityState {
  if (!manifest || !saved || !s.profile || isLinked(s, link) || !isSaved(s.profile, saved)) return s;
  const others = (weights: Record<string, number>, known: (id: string) => boolean) =>
    Object.fromEntries(Object.entries(weights).filter(([id]) => !known(id)));
  const last = saved.tweaks ?? saved;
  return {
    ...s,
    preset: cleanPreset(saved.preset, manifest) === saved.preset ? s.preset : saved.preset,
    theme_weights: { ...s.theme_weights, ...others(last.theme_weights, knownThemes(manifest)) },
    indicator_weights: { ...s.indicator_weights, ...others(last.indicator_weights, knownMeasures(manifest)) },
  };
}

/** The saved copy after a state change while a profile is active: the same profile keeps
 * its generated weights and records the sliders as tweaks; a new one (the assistant built
 * it) is kept as generated from the state; one that a link brought leaves it alone. */
export function savedFromState(s: LiveabilityState, prev: SavedProfile | null, link: SavedProfile | null = null): SavedProfile | null {
  if (!s.profile || isLinked(s, link)) return prev;
  if (prev && isSaved(s.profile, prev)) {
    const tweaked = isTweaked(prev, s);
    const { tweaks: _old, ...kept } = prev;
    void _old;
    const rest = { ...kept, ...budgetOf(s.profile) };
    return tweaked ? { ...rest, tweaks: { theme_weights: { ...s.theme_weights }, indicator_weights: { ...s.indicator_weights } } } : rest;
  }
  return {
    name: s.profile.name,
    description: s.profile.description ?? "",
    rationale: s.profile.rationale ?? "",
    preset: s.preset,
    theme_weights: { ...s.theme_weights },
    indicator_weights: { ...s.indicator_weights },
    ...budgetOf(s.profile),
  };
}
