import { readFileSync } from "node:fs";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import type { WeightProfile } from "./contracts.gen";
import type { Manifest } from "./data";
import { type SavedProfile, asKept, cleanProfile, fromLink, isLinked, isTweaked, profileState, readSavedProfile, savedFromProfile, savedFromState } from "./profileStore";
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

  it("has its texts as a reload gives them back", () => {
    const saved = savedFromProfile({ ...generated, name: "Ann\n" + "🌞".repeat(60), rationale: "Sun.\tSchools." }, "two\nkids");
    expect(saved).toMatchObject({ name: "Ann " + "🌞".repeat(36), description: "two kids", rationale: "Sun. Schools." });
    const reloaded = open({ ...DEFAULT_STATE, ...profileState(saved) }, saved);
    expect(reloaded.link).toBeNull();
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

describe("the budget of a profile", () => {
  const PRICE = { measure: "indicator:house_price", at_most: 320_000 };
  const RENT = { measure: "indicator:private_rent", at_most: 900 };
  const mine = savedFromProfile({ ...generated, conditions: [{ ...PRICE, at_least: null }] }, "two kids, about £320,000 to buy");
  const on = (saved: SavedProfile): LiveabilityState => ({ ...DEFAULT_STATE, ...profileState(saved) });

  it("is kept and told to the assistant", () => {
    expect(mine.conditions).toEqual([PRICE]);
    expect(cleanProfile(JSON.parse(JSON.stringify(mine)))).toEqual(mine);
    expect(on(mine).profile?.conditions).toEqual([PRICE]);
    // A rent beside it comes back from the assistant, and nothing else of a profile changes
    expect(savedFromState({ ...on(mine), profile: { ...on(mine).profile!, conditions: [PRICE, RENT] } }, mine)).toEqual({ ...mine, conditions: [PRICE, RENT] });
  });

  it("stays off once it is taken off, tweaked or not", () => {
    const off = { ...on(mine), profile: { ...on(mine).profile!, conditions: [] } };
    for (const state of [off, { ...off, theme_weights: { education: 3 } }]) {
      const saved = savedFromState(state, mine)!;
      expect(saved.conditions).toEqual([]);
      expect(on(cleanProfile(JSON.parse(JSON.stringify(saved)))!).profile?.conditions).toEqual([]);
    }
  });

  it("is not in the address, and is back on the reader's own reload", () => {
    const hash = encodeHash(on(mine));
    expect(decodeURIComponent(hash)).not.toMatch(/320|conditions|house_price/);
    const { state, link } = open(on(mine), mine);
    expect(link).toBeNull();
    expect(state.profile?.conditions).toEqual([PRICE]);
    // To anybody else the link names a profile without one
    const theirs = open(on(mine), null);
    expect(theirs.state.profile).not.toHaveProperty("conditions");
    expect(theirs.link).not.toHaveProperty("conditions");
    expect(savedFromState(theirs.state, theirs.link)).not.toHaveProperty("conditions");
  });

  it("is not there in a profile saved before, until the assistant has read it", () => {
    const old = savedFromProfile(generated, "two kids, about £320,000 to buy");
    expect(old).not.toHaveProperty("conditions");
    expect(on(old).profile).not.toHaveProperty("conditions");
    const answered = normaliseState({ ...on(old), profile: { ...on(old).profile!, conditions: [{ ...PRICE, at_least: null }] } });
    expect(savedFromState(answered, old)).toEqual({ ...old, conditions: [PRICE] });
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

describe("a saved profile and a data pack without one of its measures", () => {
  const full = JSON.parse(readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8")) as Manifest;
  const lacking = { ...full, scored_indicators: full.scored_indicators.filter((id) => id !== "sunshine"), presets: { balanced: full.presets.balanced } };
  const mine: SavedProfile = { ...savedFromProfile(generated, "young professional, sun deficit"), theme_weights: { education: 1.25, theme_of_old: 2 } };

  /** One visit, as the page's provider makes it: the state shown, and the address and the
   * saved copy it leaves behind. */
  function visit(manifest: Manifest, saved: SavedProfile, address?: string, change: Partial<LiveabilityState> = {}) {
    const read = normaliseState({ ...DEFAULT_STATE, ...(address ? decodeHash(address) : profileState(saved)) });
    const { state: opening, link } = address ? fromLink(read, saved) : { state: read, link: null };
    const state = { ...normaliseState(opening, manifest), ...change };
    const own = asKept(state, saved, link, manifest);
    return { state, link, address: encodeHash(own), saved: savedFromState(own, saved, link)! };
  }

  it("is shown without it and stays whole", () => {
    let last = visit(lacking, mine);
    // ... and is still the reader's own on a reload
    for (const next of [last, visit(lacking, last.saved, last.address)]) {
      expect(next.state.theme_weights).toEqual({ education: 1.25 });
      expect(next.state.indicator_weights).toEqual({});
      expect(next.state.preset).toBe("balanced");
      expect(next.link).toBeNull();
      expect(next.saved).toEqual(mine);
      // Nothing was moved, so there is nothing to reset
      expect(isTweaked(cleanProfile(next.saved, lacking)!, next.state)).toBe(false);
      last = next;
    }
    // The pack that has it finds everything where it was
    const back = visit(full, last.saved, last.address);
    expect(back.link).toBeNull();
    expect(back.state).toMatchObject({ preset: "young_professional", indicator_weights: { sunshine: 2 } });
    expect(back.state.theme_weights).toEqual({ education: 1.25 });
  });

  it("keeps it beside a slider moved since", () => {
    const moved = visit(lacking, mine, undefined, { theme_weights: { education: 1.25, safety: 3 } });
    expect(moved.saved).toEqual({
      ...mine,
      tweaks: { theme_weights: { education: 1.25, safety: 3, theme_of_old: 2 }, indicator_weights: { sunshine: 2 } },
    });
    const back = visit(full, moved.saved, moved.address);
    expect(back.link).toBeNull();
    expect(back.state.theme_weights).toEqual({ education: 1.25, safety: 3 });
    expect(back.state.indicator_weights).toEqual({ sunshine: 2 });
  });

  it("adds nothing to a link's profile, a new one or none", () => {
    const shown = normaliseState({ ...DEFAULT_STATE, ...profileState(mine) }, lacking);
    const named = { ...shown, profile: { name: mine.name, description: "", rationale: "" } };
    expect(asKept(named, mine, savedFromState(named, null), lacking)).toBe(named);
    for (const profile of [null, { name: "Retired", description: "", rationale: "" }, { ...shown.profile!, rationale: "Another." }]) {
      const s = { ...shown, profile };
      expect(asKept(s, mine, null, lacking)).toBe(s);
    }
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
