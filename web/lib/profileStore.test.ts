import { afterEach, describe, expect, it, vi } from "vitest";

import type { WeightProfile } from "./contracts.gen";
import { type SavedProfile, fromLink, isLinked, isTweaked, profileState, readSavedProfile, savedFromProfile, savedFromState } from "./profileStore";
import { DEFAULT_STATE, type LiveabilityState, normaliseState } from "./state";
import { decodeHash, encodeHash } from "./urlState";

const generated: WeightProfile = {
  preset: "young_professional",
  theme_weights: { education: 1.25 },
  indicator_weights: { sunshine: 2 },
  name: "Young professional · Sunshine",
  rationale: "Starts from Young professional; Education counts more.",
  locale: "en",
  engine: "rules",
  engine_reason: "free_model",
};

describe("the saved profile", () => {
  it("is built from a generated profile and seeds the state", () => {
    const saved = savedFromProfile(generated, "young professional, sun deficit");
    expect(saved.description).toBe("young professional, sun deficit");
    expect(saved.engine).toBe("rules");
    const seed = profileState(saved);
    expect(seed.preset).toBe("young_professional");
    expect(seed.theme_weights).toEqual({ education: 1.25 });
    expect(seed.indicator_weights).toEqual({ sunshine: 2 });
    expect(seed.profile).toEqual({ name: generated.name, description: "young professional, sun deficit", rationale: generated.rationale });
  });

  it("records the sliders as tweaks and seeds them back, and Reset-style data stays", () => {
    const saved = savedFromProfile(generated, "x");
    const state = { ...DEFAULT_STATE, ...profileState(saved), theme_weights: { education: 1.25, safety: 3 } };
    expect(isTweaked(saved, state)).toBe(true);
    const next = savedFromState(state, saved);
    expect(next?.tweaks?.theme_weights).toEqual({ education: 1.25, safety: 3 });
    expect(next?.theme_weights).toEqual({ education: 1.25 });
    expect(profileState(next!).theme_weights).toEqual({ education: 1.25, safety: 3 });
    const back = savedFromState({ ...state, theme_weights: { education: 1.25 } }, next);
    expect(back?.tweaks).toBeUndefined();
  });

  it("keeps a profile the assistant built as generated", () => {
    const state = {
      ...DEFAULT_STATE,
      preset: "retiree",
      theme_weights: { health: 2.5 },
      profile: { name: "Retired · Asthma", description: "I'm retired and have asthma", rationale: "Starts from Retired." },
    };
    const saved = savedFromState(state, savedFromProfile(generated, "x"));
    expect(saved?.name).toBe("Retired · Asthma");
    expect(saved?.preset).toBe("retiree");
    expect(saved?.theme_weights).toEqual({ health: 2.5 });
    expect(saved?.tweaks).toBeUndefined();
  });

  it("leaves the saved copy alone when no profile is active", () => {
    const saved = savedFromProfile(generated, "x");
    expect(savedFromState(DEFAULT_STATE, saved)).toBe(saved);
  });
});

/** The page opened on an address: what the hash of `s` gives a browser that keeps `saved`. */
const open = (s: LiveabilityState, saved: SavedProfile | null) =>
  fromLink(normaliseState({ ...DEFAULT_STATE, ...decodeHash(encodeHash(s)) }), saved);

describe("a profile a link names", () => {
  const mine = savedFromProfile(generated, "young professional, sun deficit");
  const tweaks = { theme_weights: { education: 1.25, safety: 3 }, indicator_weights: { sunshine: 2 } };
  const theirs: LiveabilityState = {
    ...DEFAULT_STATE,
    preset: "retiree",
    theme_weights: { health: 2.5 },
    profile: { name: "Retired · Asthma", description: "I'm retired and have asthma", rationale: "Starts from Retired." },
  };

  it("is shown and not saved, over a saved profile or none", () => {
    for (const saved of [mine, null]) {
      const { state, link } = open(theirs, saved);
      expect(state.profile?.name).toBe("Retired · Asthma");
      expect(link).toMatchObject({ name: "Retired · Asthma", preset: "retiree", theme_weights: { health: 2.5 } });
      expect(savedFromState(state, saved, link)).toBe(saved);
      // ... nor once the reader has moved a slider or the assistant has answered
      const moved = normaliseState({ ...state, theme_weights: { health: 1 } });
      expect(savedFromState(moved, saved, link)).toBe(saved);
    }
  });

  it("does not touch the tweaks of a saved profile of the same name", () => {
    const tweaked: SavedProfile = { ...mine, tweaks };
    const { state, link } = open({ ...DEFAULT_STATE, ...profileState(mine) }, tweaked);
    expect(link).not.toBeNull();
    expect(savedFromState(state, tweaked, link)).toBe(tweaked);
  });

  it("is the reader's own on a reload, with its description and its Reset", () => {
    for (const saved of [mine, { ...mine, tweaks }]) {
      const { state, link } = open({ ...DEFAULT_STATE, ...profileState(saved) }, saved);
      expect(link).toBeNull();
      expect(state.profile).toEqual(profileState(saved).profile);
      expect(savedFromState(state, saved, link)).toEqual(saved);
      expect(isTweaked(saved, state)).toBe("tweaks" in saved);
    }
  });

  it("becomes the reader's when they keep it, tweaks and all", () => {
    const { state, link } = open(theirs, mine);
    const kept = savedFromState({ ...state, theme_weights: { health: 1 } }, link);
    expect(kept).toMatchObject({ name: "Retired · Asthma", theme_weights: { health: 2.5 }, tweaks: { theme_weights: { health: 1 } } });
  });

  it("gives way to a profile built here, whatever its name", () => {
    const { state, link } = open(theirs, mine);
    expect(isLinked(state, link)).toBe(true);
    expect(isLinked({ ...state, profile: null }, link)).toBe(false);
    const built = { ...state, profile: { name: "Retired · Asthma", description: "retired, asthma, a dog", rationale: "Starts from Retired." } };
    expect(isLinked(built, link)).toBe(false);
    expect(savedFromState(built, mine, link)?.description).toBe("retired, asthma, a dog");
  });
});

describe("a profile saved by an earlier release", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("with a weight past the sliders' end is still the reader's own, at the end", () => {
    // v0.7.2's assistant could set safety to 4 (#337), and the browser kept it
    const stored = {
      ...savedFromProfile(generated, "young professional, sun deficit"),
      theme_weights: { education: 3.5 },
      tweaks: { theme_weights: { education: 3.5, safety: 4 }, indicator_weights: { sunshine: -1 } },
    };
    vi.stubGlobal("localStorage", { getItem: () => JSON.stringify(stored) });
    const saved = readSavedProfile()!;
    expect(saved.theme_weights).toEqual({ education: 3 });
    expect(saved.tweaks).toEqual({ theme_weights: { education: 3, safety: 3 }, indicator_weights: { sunshine: 0 } });
    const { state, link } = open({ ...DEFAULT_STATE, ...profileState(saved) }, saved);
    expect(link).toBeNull();
    expect(state.profile?.description).toBe("young professional, sun deficit");
  });
});
