import { readFileSync } from "node:fs";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import type { LiveabilityState as WireState } from "./contracts.gen";
import type { Manifest } from "./data";
import { cleanProfile } from "./profileStore";
import { readShortlist } from "./shortlistStore";
import { DEFAULT_STATE, cleanShortlist, effectiveWeights, normaliseState, oneLine, withPageBox, withoutBox } from "./state";
import { decodeHash, encodeHash } from "./urlState";

const manifest = JSON.parse(
  readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"),
) as Manifest;

/** A state as it may arrive: from the address, the browser's storage or the assistant. */
const given = (s: object) => s as Partial<WireState>;
const link = (h: object) => `#${encodeURIComponent(JSON.stringify(h))}`;
/** What the page makes of an address: read before the manifest arrives, checked after. */
const opened = (h: object) => normaliseState(normaliseState({ ...DEFAULT_STATE, ...decodeHash(link(h)) }), manifest);

/** Names from another data pack, or no pack's: this one has nothing under them. */
const NAMES = ["school_meals", "constructor", "toString", "_old", "School meals"];

describe("the page's state", () => {
  it("keeps only the themes, measures, presets and layers the manifest has", () => {
    for (const name of NAMES) {
      const s = opened({ p: name, w: JSON.parse(`{"${name}": 3, "safety": 2}`), i: JSON.parse(`{"${name}": 2, "sunshine": 2}`), l: `theme:${name}`, n: "Ann" });
      expect(s.preset, name).toBe("balanced");
      expect(Object.keys(s.theme_weights), name).toEqual(["safety"]);
      expect(Object.keys(s.indicator_weights), name).toEqual(["sunshine"]);
      expect(s.map.layer, name).toBe("overall");
      expect(opened({ l: `indicator:${name}` }).map.layer, name).toBe("overall");
      expect(effectiveWeights(manifest, { ...DEFAULT_STATE, preset: name }).themes).toEqual(manifest.presets.balanced.themes);
    }
    // A context measure can colour the map but counts toward no score
    const context = opened({ i: { radon_potential: 2 }, l: "indicator:radon_potential" });
    expect(context.indicator_weights).toEqual({});
    expect(context.map.layer).toBe("indicator:radon_potential");
  });

  it("leaves out what no address could mean before the manifest is there", () => {
    const h = { p: "a\nb", w: { "Not an id": 3, ["a_long_name_".repeat(6)]: 1, safety: 2 }, l: "banana", s: "x\ny" };
    const s = normaliseState({ ...DEFAULT_STATE, ...decodeHash(link(h)) });
    expect(s.theme_weights).toEqual({ safety: 2 });
    expect(s).toMatchObject({ preset: "balanced", indicator_weights: {}, map: { layer: "overall", selected: null } });
    const many = Object.fromEntries(Array.from({ length: 5_000 }, (_, i) => [`k${i}`, 1]));
    expect(Object.keys(decodeHash(link({ w: many })).theme_weights!)).toHaveLength(100);
  });

  it("keeps of a budget what the assistant would", () => {
    const price = (at_most: unknown, more = {}) => ({ measure: "indicator:house_price", at_most, ...more });
    const kept = (conditions: unknown) =>
      normaliseState(given({ ...DEFAULT_STATE, profile: { name: "Ann", description: "", rationale: "", conditions } }), manifest).profile?.conditions ?? undefined;
    const rent = { measure: "indicator:private_rent", at_most: 900 };
    expect(kept([price(3e5)])).toEqual([price(3e5)]);
    expect(kept([price(3e5, { at_least: 5, x: 1 }), price(1e5), rent])).toEqual([price(3e5), rent]);
    expect(kept([])).toEqual([]);
    const measures = ["house_price", "indicator:gp_distance", "constructor", "__proto__", 5, null];
    const junk: unknown[] = [null, "x", 7, {}, price(3e5), [null], [[]], [{}], ...measures.map((measure) => [{ measure, at_most: 3e5 }])];
    junk.push(...["300000", true, null, 0, -5, 29_999, 1e8, NaN, Infinity].map((v) => [price(v)]));
    for (const conditions of junk) expect(kept(conditions), JSON.stringify(conditions)).toBeUndefined();
    // What is clean stays the same object, as the assistant writes it out
    const sent = { ...DEFAULT_STATE, profile: { name: "Ann", description: "", rationale: "", conditions: [price(3e5, { at_least: null })] } };
    expect(normaliseState(given(sent), manifest)).toBe(sent);
    const none = { ...DEFAULT_STATE, profile: { name: "Ann", description: "", rationale: "", conditions: null } };
    expect(normaliseState(none, manifest)).toBe(none);
  });

  it("keeps every link the page itself makes", () => {
    const areas = ["E01011350", "W01001939", "S01008417", "N20002014", "I01018469"];
    const layers = ["overall", ...Object.keys(manifest.themes).map((t) => `theme:${t}`), ...manifest.indicators.map((i) => `indicator:${i.id}`)];
    const themes = Object.fromEntries(Object.keys(manifest.themes).map((t, i) => [t, (i % 13) / 4]));
    const measures = Object.fromEntries(manifest.scored_indicators.map((id, i) => [id, (i % 13) / 4]));
    for (const [n, layer] of layers.entries()) {
      const preset = Object.keys(manifest.presets)[n % 5];
      const s = {
        ...DEFAULT_STATE,
        preset,
        theme_weights: n % 2 ? themes : {},
        indicator_weights: n % 3 ? measures : {},
        profile: n % 4 ? { name: `Gweithiwr ifanc · Haul ${n} 🌞`, description: "", rationale: "" } : null,
        compare_within: (["uk", "nation", "urban_rural"] as const)[n % 3],
        compare_within_urban_rural: n % 3 === 2,
        map: { ...DEFAULT_STATE.map, layer, selected: areas[n % 5] },
      };
      expect(normaliseState({ ...DEFAULT_STATE, ...decodeHash(encodeHash(s)) }, manifest)).toEqual(s);
    }
  });

  it("holds weights to the sliders and drops what is no number", () => {
    const s = normaliseState(given({ theme_weights: { safety: 9, health: -1, housing: "3", climate: NaN, transport: { a: 1 }, education: 1.25 } }), manifest);
    expect(s.theme_weights).toEqual({ safety: 3, health: 0, education: 1.25 });
  });

  it("gives a field of the wrong shape its default", () => {
    const keys = ["preset", "locale", "theme_weights", "indicator_weights", "profile", "compare_within", "mode", "map", "shortlist"] as const;
    for (const wrong of [null, 7, "text", [1, "a"], [[]], [{ code: 5 }], { name: 5 }, { a: 1 }]) {
      for (const key of keys) {
        expect(normaliseState(given({ [key]: wrong }), manifest)[key], `${key}: ${JSON.stringify(wrong)}`).toEqual(DEFAULT_STATE[key]);
      }
      for (const key of ["bbox", "layer", "highlighted", "selected", "pois"] as const) {
        expect(normaliseState(given({ map: { [key]: wrong } }), manifest).map[key], key).toEqual(DEFAULT_STATE.map[key]);
      }
    }
    expect(normaliseState(given({ map: { bbox: [0, 0, 999, 1] } })).map.bbox).toBeNull();
    expect(normaliseState(given({ nope: 1 }))).not.toHaveProperty("nope");
  });

  it("holds each list to its most", () => {
    const codes = Array.from({ length: 150 }, (_, i) => `E0${1000 + i}`);
    const pois = codes.map((name) => ({ category: "pub", name, point: { lat: 53, lon: -1 } }));
    const s = normaliseState(given({ map: { highlighted: ["e01", ...codes], pois }, shortlist: codes.map((code) => ({ code, name: code })) }), manifest);
    expect(s.map.highlighted).toEqual(codes.slice(0, 100));
    expect(s.map.pois.map((p) => p.name)).toEqual(codes.slice(0, 100));
    expect(s.shortlist.map((i) => i.code)).toEqual(codes.slice(0, 100));
  });

  it("names a marker by one line of text", () => {
    const point = { lat: 53, lon: -1 };
    const pois = [
      { category: "pub", name: "The\nOak" + "x".repeat(300), point },
      { category: "a\tb", name: null, point },
      { category: "pub", name: { a: 1 }, point },
      { category: "pub", name: "The Ash", point },
    ];
    const named = normaliseState(given({ map: { pois } }), manifest).map.pois;
    expect(named.map((p) => [p.category, p.name])).toEqual([["pub", "The Oak" + "x".repeat(248)], ["a b", null], ["pub", null], ["pub", "The Ash"]]);
    expect(named[3]).toBe(pois[3]);
  });

  it("keeps the place that a neighbourhood was opened for, by its id alone", () => {
    const kept = (selected_for: unknown) => normaliseState(given({ map: { selected: "E02005746", selected_for } }), manifest).map.selected_for;
    expect(kept({ code: "E02005746", place: "osm:24905097", name: "Skipton" })).toEqual({ code: "E02005746", place: "osm:24905097" });
    for (const bad of ["osm:1", 5, [], {}, { code: "E02005746" }, { code: 5, place: "osm:1" }, { code: "E02005746", place: "Skip ton" }]) expect(kept(bad)).toBeNull();
  });

  it("is the same object once it is clean, so checking it again changes nothing", () => {
    const messy = given({
      preset: "family", theme_weights: { safety: 2, nope: 1 }, profile: { name: " a  b\n" + "🌞".repeat(60), rationale: "x\ty" },
      map: { bbox: [-1.6, 53.7, -1.4, 53.9], highlighted: ["E02000001", 5], layer: "nope", selected_for: { code: "E02000001", place: "osm:1", more: 1 }, pois: [{ point: { lat: 53, lon: -1 }, name: "The Oak", category: "pub" }, {}] },
      shortlist: [{ code: "E01011350", name: { a: 1 }, note: 5, centre: "x" }, { code: "E01011350", name: "again" }, { code: "LS6", name: "LS6", note: null, centre: null }],
    });
    for (const m of [undefined, manifest]) {
      const once = normaliseState(messy, m);
      expect(normaliseState(once, m)).toBe(once);
    }
    const clean = normaliseState(messy, manifest);
    // A slider moved leaves the map's part as it was: the map would redraw for a new one
    const moved = normaliseState({ ...clean, theme_weights: { safety: 1 } }, manifest);
    expect(moved.map).toBe(clean.map);
    expect(moved.shortlist).toBe(clean.shortlist);
    expect(clean.map.pois).toHaveLength(1);
  });
});

describe("the saved copies", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("are read with the same rules", () => {
    const stored = {
      name: "Young professional", description: "a\nb", rationale: 5, engine: "rules", preset: "constructor",
      theme_weights: { education: 1.25, nope: 3, safety: "high" }, indicator_weights: { sunshine: 9 },
      tweaks: { theme_weights: { nope: 1, education: 2 }, indicator_weights: [] },
    };
    expect(cleanProfile(stored, manifest)).toEqual({
      name: "Young professional", description: "a b", rationale: "", engine: "rules", preset: "balanced",
      theme_weights: { education: 1.25 }, indicator_weights: { sunshine: 3 },
      tweaks: { theme_weights: { education: 2 }, indicator_weights: {} },
    });
    for (const none of [null, 5, [], {}, { name: "\n" }, { name: 5, preset: "family" }]) expect(cleanProfile(none)).toBeNull();
  });

  it("keep a shortlist's areas, whatever became of their names", () => {
    const rows = [
      { code: "E01011350", name: { a: 1 }, note: { b: 1 }, centre: "x" },
      { code: "E01011351", name: "Leeds\n034A", note: "near\twork", centre: { lat: 999, lon: 0 } },
      { code: "I01018469", name: "Rathmines", centre: { lat: 53.3, lon: -6.2 } },
      { code: "I01018469", name: "Rathmines again" },
      { code: "<b>", name: "x" }, { name: "no code" }, null, "x",
    ];
    expect(cleanShortlist(rows)).toEqual([
      { code: "E01011350", name: "E01011350", note: null, centre: null },
      { code: "E01011351", name: "Leeds 034A", note: "near work", centre: null },
      { code: "I01018469", name: "Rathmines", centre: { lat: 53.3, lon: -6.2 } },
    ]);
    expect(cleanShortlist({ length: 3 })).toEqual([]);
    for (const [stored, read] of [[JSON.stringify(rows), cleanShortlist(rows)], ["{}", []], ["null", []], ["[", []]] as const) {
      vi.stubGlobal("localStorage", { getItem: () => stored });
      expect(readShortlist(), stored.slice(0, 5)).toEqual(read);
    }
  });
});

// The same cases, with the same answers, as api/tests/test_page_state.py: the two sides
// must keep one text, or the page takes its own profile for a new one when it comes back
const ONE_LINE: [string, string][] = [
  ["a".repeat(41), "a".repeat(40)],
  ["a".repeat(39) + "🌞", "a".repeat(39) + "🌞"],
  ["a".repeat(40) + "🌞", "a".repeat(40)],
  ["a".repeat(39) + "\ud83c", "a".repeat(39)],
  ["\udf1e sun", "sun"],
  ["one\ntwo\r\nthree\u2028four\u0085five\tsix", "one two three four five six"],
  ["a\u200bb\u202ec\ufeffd\x00e\x7ff\u00adg", "abcdefg"],
  ["  Haul  a  glaw  ", "Haul a glaw"],
  ["a".repeat(39) + " b", "a".repeat(39)],
  ["Teulu · Gàidhlig – Éire’s", "Teulu · Gàidhlig – Éire’s"],
  ["\u200b \n", ""],
];

describe("a name", () => {
  it("is one line of whole characters", () => {
    for (const [text, kept] of ONE_LINE) {
      expect(oneLine(text, 40)).toBe(kept);
      expect(oneLine(kept, 40)).toBe(kept);
      expect(decodeHash(link({ n: text })).profile?.name ?? "").toBe(kept);
    }
  });
});

describe("the box of an answer", () => {
  const at = (bbox: [number, number, number, number] | null) =>
    normaliseState({ map: { layer: "overall", highlighted: [], selected: null, pois: [], bbox } });
  const LEEDS: [number, number, number, number] = [-1.8, 53.7, -1.3, 53.9];
  const page = at([...LEEDS]);

  it("does not go out with the question, and nothing else is left out", () => {
    const asked = withoutBox(page);
    expect(asked).toEqual({ ...page, map: { ...page.map, bbox: null } });
    expect(page.map.bbox).toEqual(LEEDS);
    // An agent that has been given nothing yet
    expect(withoutBox({})).toEqual({});
    expect(withoutBox(undefined)).toBeUndefined();
  });

  it("is new to the map when a tool set it, with the page's corners or others (#361)", () => {
    for (const box of [LEEDS, [-3.3, 55.9, -3.1, 56]] as [number, number, number, number][]) {
      const answer = at([...box]);
      expect(withPageBox(page, withoutBox(page), answer).map.bbox).toBe(answer.map.bbox);
    }
  });

  it("is the page's own when no tool set one: the map stays where the reader has it (#285)", () => {
    const answer = { ...at(null), preset: "family" };
    const next = withPageBox(page, withoutBox(page), answer);
    expect(next.map.bbox).toBe(page.map.bbox);
    expect(next.preset).toBe("family");
  });

  it("is the page's own when a later tool of the same run repeats it", () => {
    const ranked = at([...LEEDS]);
    const shown = withPageBox(page, withoutBox(page), ranked);
    expect(withPageBox(shown, ranked, at([...LEEDS])).map.bbox).toBe(shown.map.bbox);
  });
});
