/**
 * The state shared with the assistant (mirrors lix_api.agent.state.LiveabilityState).
 * The page and the assistant both write it; AG-UI keeps them in sync.
 */
import type { Condition, LiveabilityState as WireState, MapView, Poi, Point, ProfileRef, ShortlistItem } from "./contracts.gen";
import type { Manifest } from "./data";
import { LOCALES } from "./i18n";

export type { Poi, ProfileRef, ShortlistItem };

/** The wire type has optional fields (they have defaults); the page always fills them in. */
export type LiveabilityState = Omit<Required<WireState>, "map" | "theme_weights" | "indicator_weights"> & {
  map: Required<MapView> & { pois: Poi[]; highlighted: string[] };
  theme_weights: Record<string, number>;
  indicator_weights: Record<string, number>;
  profile: ProfileRef | null;
  shortlist: ShortlistItem[];
};

export type Bbox = [number, number, number, number];

export const DEFAULT_STATE: LiveabilityState = {
  preset: "balanced",
  locale: "en",
  theme_weights: {},
  indicator_weights: {},
  profile: null,
  compare_within: "uk",
  compare_within_urban_rural: false,
  mode: "consumer",
  map: { bbox: null, layer: "overall", highlighted: [], selected: null, selected_for: null, pois: [] },
  shortlist: [],
};

/** What map percentiles compare against: the whole country, the area's nation, or areas
 * of the same urban/rural class. The old boolean is read as "urban_rural". */
export type CompareWithin = "uk" | "nation" | "urban_rural";

export function compareWithin(s: Pick<WireState, "compare_within" | "compare_within_urban_rural">): CompareWithin {
  if (s.compare_within === "nation" || s.compare_within === "urban_rural") return s.compare_within;
  return s.compare_within_urban_rural === true ? "urban_rural" : "uk";
}

// Characters of each text, and entries of each list. The same numbers are in
// lix_api.agent.state
export const MAX_WEIGHT = 3;
export const MAX_PROFILE_NAME = 40;
export const MAX_DESCRIPTION = 500;
export const MAX_RATIONALE = 200;
const MAX_AREA_NAME = 120;
const MAX_NOTE = 200;
const MAX_MARKER = 255;
export const MAX_SHORTLIST = 100;
const MAX_ON_MAP = 100;
/** More weights than any pack has measures */
const MAX_IDS = 100;

/** How every theme, measure and preset id is written. */
const ID = /^[a-z][a-z0-9_]{0,59}$/;
/** A small area of any of the five nations ("E01011350"). */
const SMALL_AREA = /^[A-Z]\d{8}$/;
/** Any area's code: a small area, a council, or a postcode district ("LS6"). */
const CODE = /^[A-Z0-9]{1,12}$/;

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
/** Whether the pack's list `o` has an entry under `key`. */
const has = (o: object | undefined, key: string) => !!o && Object.hasOwn(o, key);
const items = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
/** The entries that pass, at most `max`: the list itself when that is all of them, so what
 * draws from it sees no change. */
const kept = (list: unknown[], max: number, ok: (v: unknown) => boolean): unknown[] =>
  list.length <= max && list.every(ok) ? list : list.filter(ok).slice(0, max);
const upTo = (v: unknown, limit: number) => typeof v === "number" && Math.abs(v) <= limit;
const isPoint = (v: unknown): v is Point => isObject(v) && upTo(v.lat, 90) && upTo(v.lon, 180);

/**
 * A text as one line of at most `max` whole characters, without what cannot be seen
 * (control and format characters, half of a character cut in two); "" when it is no text.
 * `one_line` in lix_api.agent.state is the same rule.
 */
export function oneLine(v: unknown, max: number): string {
  if (typeof v !== "string") return "";
  const line = v
    .slice(0, max * 10)
    .replace(/[\t\n\v\f\r\u0085\u2028\u2029]/g, " ")
    .replace(/[\p{Cc}\p{Cf}\p{Cs}]/gu, "")
    .replace(/ +/g, " ")
    .replace(/^ /, "");
  return [...line].slice(0, max).join("").replace(/ $/, "");
}

/** Weights by the ids that `known` accepts, held to the sliders' range. */
export function cleanWeights(v: unknown, known: (id: string) => boolean = () => true): Record<string, number> {
  if (!isObject(v)) return {};
  const all = Object.entries(v);
  const good = all.filter((e): e is [string, number] => ID.test(e[0]) && known(e[0]) && Number.isFinite(e[1])).slice(0, MAX_IDS);
  const held = good.map(([id, w]): [string, number] => [id, Math.min(MAX_WEIGHT, Math.max(0, w))]);
  const same = held.length === all.length && held.every(([id, w]) => w === v[id]);
  return same ? (v as Record<string, number>) : Object.fromEntries(held);
}

/** What the manifest knows; before it arrives, whatever is written as an id. */
export const knownThemes = (m?: Manifest | null) => (id: string) => !m || has(m.themes, id);
/** The measures a multiplier can act on: a context measure counts toward no score. */
export const knownMeasures = (m?: Manifest | null) => (id: string) => !m || m.scored_indicators.includes(id);

export function cleanPreset(v: unknown, m?: Manifest | null): string {
  if (typeof v === "string" && ID.test(v) && (!m || has(m.presets, v))) return v;
  return m?.default_preset ?? DEFAULT_STATE.preset;
}

/** A layer there is: the overall score, a theme, or a measure of any role (one the map
 * cannot draw says so in the legend). */
export function cleanLayer(v: unknown, m?: Manifest | null): string {
  const [kind, id, ...rest] = typeof v === "string" ? v.split(":") : [];
  const known =
    rest.length === 0 &&
    ID.test(id ?? "") &&
    (kind === "theme" ? knownThemes(m)(id) : kind === "indicator" && (!m || m.indicators.some((i) => i.id === id)));
  return known ? (v as string) : DEFAULT_STATE.map.layer;
}

/** A place's id in the gazetteer ("osgb4000000074574457", "osm:24905097"). */
const PLACE_ID = /^[A-Za-z0-9:_-]{1,40}$/;

/** The place that an open neighbourhood was asked for by: its code, and the place's id. */
export const cleanOpenedFor = (v: unknown): { code: string; place: string } | null =>
  isObject(v) && typeof v.code === "string" && SMALL_AREA.test(v.code) && typeof v.place === "string" && PLACE_ID.test(v.place)
    ? sameOr(v, { code: v.code, place: v.place })
    : null;

export const cleanSelected = (v: unknown): string | null => (typeof v === "string" && SMALL_AREA.test(v) ? v : null);

/** Saved areas: each code once, with a name to show. An area this pack does not have
 * stays, since the list outlives a change of pack. */
export function cleanShortlist(v: unknown): ShortlistItem[] {
  const seen = new Set<string>();
  const rows: ShortlistItem[] = [];
  for (const item of items(v)) {
    if (!isObject(item) || typeof item.code !== "string" || !CODE.test(item.code) || seen.has(item.code)) continue;
    seen.add(item.code);
    const name = oneLine(item.name, MAX_AREA_NAME) || item.code;
    const note = item.note == null ? item.note : oneLine(item.note, MAX_NOTE) || null;
    const centre = item.centre == null || isPoint(item.centre) ? item.centre : null;
    const same = name === item.name && note === item.note && centre === item.centre;
    rows.push((same ? item : { code: item.code, name, note, centre }) as unknown as ShortlistItem);
    if (rows.length === MAX_SHORTLIST) break;
  }
  const list = items(v) as ShortlistItem[];
  return rows.length === list.length && rows.every((r, i) => r === list[i]) ? list : rows;
}

/** What a budget can be of, and the figures that can be one: £ for a home, £ a month for a
 * rent. The same numbers are in lix_api.services.budget. */
const BUDGETS: Record<string, readonly [number, number]> = {
  "indicator:house_price": [30_000, 10_000_000],
  "indicator:private_rent": [100, 20_000],
};

/**
 * The budget of a profile, which the assistant holds every list to: each of the two measures
 * once, with one figure in its range. An empty list is a budget that was taken off. Undefined
 * where nothing that can be read was given: the assistant then reads the description
 * (`limits_kept` in lix_api.services.budget is the same rule).
 */
export function cleanBudget(v: unknown, m?: Manifest | null): Condition[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const seen = new Set<string>();
  const good = v.slice(0, 10).filter((c): c is Condition => {
    if (!isObject(c) || typeof c.measure !== "string" || seen.has(c.measure) || !has(BUDGETS, c.measure)) return false;
    const [low, high] = BUDGETS[c.measure];
    const id = c.measure.slice("indicator:".length);
    if (typeof c.at_most !== "number" || !(low <= c.at_most && c.at_most <= high)) return false;
    if (m && !m.indicators.some((i) => i.id === id)) return false;
    seen.add(c.measure);
    return true;
  });
  if (!good.length && v.length) return undefined;
  const same =
    good.length === v.length &&
    good.every((c) => c.at_least == null && Object.keys(c).every((k) => k === "measure" || k === "at_most" || k === "at_least"));
  return same ? (v as Condition[]) : good.map(({ measure, at_most }) => ({ measure, at_most }));
}

function cleanProfileRef(v: unknown, m?: Manifest | null): ProfileRef | null {
  if (!isObject(v)) return null;
  const name = oneLine(v.name, MAX_PROFILE_NAME);
  if (!name) return null;
  const description = oneLine(v.description, MAX_DESCRIPTION);
  const rationale = oneLine(v.rationale, MAX_RATIONALE);
  const conditions = cleanBudget(v.conditions, m);
  const same = name === v.name && description === v.description && rationale === v.rationale && conditions === (v.conditions ?? undefined);
  return same ? (v as unknown as ProfileRef) : { name, description, rationale, ...(conditions && { conditions }) };
}

/** The assistant's markers, each named by one line of text. */
function cleanMarkers(v: unknown): Poi[] {
  const places = kept(items(v), MAX_ON_MAP, (p) => isObject(p) && isPoint(p.point) && typeof p.category === "string") as Poi[];
  const named = places.map((p) => {
    const category = oneLine(p.category, MAX_MARKER);
    const name = p.name == null ? p.name : oneLine(p.name, MAX_MARKER) || null;
    return category === p.category && name === p.name ? p : { ...p, category, name };
  });
  return named.every((p, i) => p === places[i]) ? places : named;
}

function cleanMap(v: unknown, m?: Manifest | null): LiveabilityState["map"] {
  if (!isObject(v)) return DEFAULT_STATE.map;
  const box = v.bbox;
  const boxed = Array.isArray(box) && box.length === 4 && box.every((n, i) => upTo(n, i % 2 ? 90 : 180));
  return sameOr(v, {
    bbox: boxed ? (box as Bbox) : null,
    layer: cleanLayer(v.layer, m),
    highlighted: kept(items(v.highlighted), MAX_ON_MAP, (c) => typeof c === "string" && CODE.test(c)) as string[],
    selected: cleanSelected(v.selected),
    selected_for: cleanOpenedFor(v.selected_for),
    pois: cleanMarkers(v.pois),
  });
}

/** `before` itself when `after` holds the same values and nothing else is in it. */
function sameOr<T extends object>(before: object, after: T): T {
  const was = before as Record<string, unknown>;
  const same = Object.keys(was).length === Object.keys(after).length && Object.entries(after).every(([k, v]) => k in was && was[k] === v);
  return same ? (before as T) : after;
}

const oneOf = <T extends string>(v: unknown, values: readonly T[]): T => (values.includes(v as T) ? (v as T) : values[0]);

/**
 * The state with every field present and only values the page knows: the one rule for the
 * address, this browser's saved copies and the assistant's snapshots (which may be partial).
 * The manifest says which themes, measures, presets and layers there are; the address is
 * read before it arrives, so the page asks again when it has. A state that is clean comes
 * back as the same object, and its parts as the same parts.
 */
export function normaliseState(s: Partial<WireState> | undefined, manifest?: Manifest | null): LiveabilityState {
  const from: Partial<WireState> = isObject(s) ? s : {};
  const within = compareWithin(from);
  return sameOr(from, {
    preset: cleanPreset(from.preset, manifest),
    locale: oneOf(from.locale, LOCALES),
    theme_weights: cleanWeights(from.theme_weights, knownThemes(manifest)),
    indicator_weights: cleanWeights(from.indicator_weights, knownMeasures(manifest)),
    profile: cleanProfileRef(from.profile, manifest),
    compare_within: within,
    compare_within_urban_rural: within === "urban_rural",
    mode: oneOf(from.mode, ["consumer", "analyst"] as const),
    map: cleanMap(from.map, manifest),
    shortlist: cleanShortlist(from.shortlist),
  });
}

/** The state a question leaves with: without the map's box, so that a box in its answer is
 * one that a tool has set. (The API never reads the page's own.) */
export function withoutBox<T>(state: T): T {
  const s = state as { map?: object } | undefined;
  return s?.map ? { ...state, map: { ...s.map, bbox: null } } : state;
}

/**
 * An answer's state with the page's own box unless a tool has set one. Every answer carries
 * the whole state, whatever it is about, and the map flies to a box that is new to it: an
 * answer about the weights must not take the map back from where the reader has moved it,
 * and the same comparison asked for twice must (#361). So corners equal to the page's say
 * nothing. No box says that no tool has set one, and the box of `before`, what the agent held
 * before, is an earlier tool's of the same run, repeated.
 */
export function withPageBox(page: LiveabilityState, before: unknown, answer: LiveabilityState): LiveabilityState {
  const is = answer.map.bbox;
  const was = isObject(before) && isObject(before.map) ? bboxOf(before.map.bbox) : null;
  if (is && !was?.every((n, i) => n === is[i])) return answer;
  return { ...answer, map: { ...answer.map, bbox: page.map.bbox } };
}

/** Preset weights with the user's overrides on top. */
export function effectiveWeights(manifest: Manifest, state: LiveabilityState) {
  const preset = manifest.presets[cleanPreset(state.preset, manifest)];
  return {
    themes: { ...preset.themes, ...(state.theme_weights ?? {}) } as Record<string, number>,
    indicators: { ...preset.indicators, ...(state.indicator_weights ?? {}) } as Record<string, number>,
  };
}

export function bboxOf(b: unknown): Bbox | null {
  return Array.isArray(b) && b.length === 4 ? (b.map(Number) as Bbox) : null;
}
