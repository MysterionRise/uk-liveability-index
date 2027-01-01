/**
 * Data the browser loads once: the build manifest (geography, indicators, themes,
 * presets, sources) and scores.parquet (per-LSOA indicator scores as uint16 × 100 with
 * a uint8 quality code each).
 */
import { type ColumnData, parquetRead } from "hyparquet";

import { DATA_URL } from "./config";
import type { Period } from "./period";
import type { ScoredIndicator } from "./scoring";

export const MISSING_U16 = 65535;
import { SCHEMA_VERSION } from "./schema";

export { SCHEMA_VERSION };

export interface IndicatorMeta extends ScoredIndicator {
  label: string;
  description: string;
  unit: string;
  direction: "higher_better" | "lower_better";
  role: "scored" | "context" | "diagnostic";
  caveats: string | null;
  sources: string[];
  /** The unit's code (lix_core.config.UNIT_CODES): what formatValue formats by */
  unit_code: string;
  /** uk: ranked against the whole country · nation: percentiles within the nation */
  benchmark: "uk" | "nation";
  /** How the score is made of the figure, and where a `threshold` gives the full one: at `good`
   * and all that is better */
  normalise: "rank" | "scale" | "threshold";
  good: number | null;
  /** Nation codes (E, W, S, N) the indicator is built for */
  coverage: string[];
  /** The measures it stands in for, in the nations that lack them */
  substitute_for?: string[];
}

export interface LevelMeta {
  /** What the publisher calls the tier (LSOA, Data Zone 2022...) */
  official: string;
  count: number | null;
  /** What the interface calls one of them, in English ("data zone") and several */
  label: string;
  labels: string;
}

export interface NationMeta {
  name: string;
  /** The country the nation belongs to (a key of Geography.countries) */
  country: string;
  ctry_cd: string;
  bbox: [number, number, number, number];
  levels: Record<string, LevelMeta>;
  /** Themes the nation's open data cannot cover: shown as limited data, left out of its overall */
  theme_gaps?: string[];
  /** The nation's name in the other interface languages */
  names?: Record<string, string>;
  /** The base of the nation's headline percentile and band: every area in the build, or
   * the nation itself where its data is thinner (absent in older packs: "all") */
  headline_within?: "all" | "nation";
}

export interface CountryMeta {
  name: string;
  /** How copy refers to it ("the UK", "Ireland") */
  short: string;
  names?: Record<string, string>;
  currency: string;
  locale: string;
  /** Null where there is no open postcode file (Ireland) */
  postcode_regex: string | null;
  bbox: [number, number, number, number];
  /** Every nation of the country, active in this build or not */
  nations: string[];
}

export interface Geography {
  build: { working_crs: number; area_key: string };
  /** The countries of the nations in this build */
  countries: Record<string, CountryMeta>;
  nations: Record<string, NationMeta>;
  /** Nation codes in this build, in config order */
  active: string[];
  /** Areas per nation in this build (a demo cut has fewer) */
  area_counts: Record<string, number>;
}

export interface PresetMeta {
  label: string;
  description: string;
  themes: Record<string, number>;
  indicators: Record<string, number>;
}

export interface Manifest {
  schema_version: number;
  generated_at: string;
  geography: Geography;
  /** Quality levels in code order: scores.parquet's q__ columns index this list */
  quality_levels: string[];
  /** Interface languages with a data-label catalogue, and whether each is reviewed */
  languages: { code: string; status: "draft" | "reviewed" }[];
  /** Translated data labels by locale (config/i18n/*.yaml), English being the manifest itself */
  i18n: Record<
    string,
    {
      themes?: unknown;
      indicators?: unknown;
      presets?: unknown;
      units?: unknown;
      flags?: unknown;
      levels?: unknown;
    }
  >;
  scored_indicators: string[];
  /** Context indicators whose percentiles the browser table also carries (mappable) */
  context_indicators?: string[];
  indicators: IndicatorMeta[];
  themes: Record<string, { label: string; description: string }>;
  default_preset: string;
  presets: Record<string, PresetMeta>;
  sources: Record<
    string,
    {
      title: string;
      licence: string;
      attribution: string;
      version?: string | null;
      fetched_at?: string | null;
      /** What period the data is for (see lib/period.ts) */
      period?: Period | null;
      stale?: boolean;
      stale_reason?: "newer_edition" | "older_than_cadence" | "none";
      /** Nation codes the source feeds (a boundary file names its nation) */
      coverage?: string[];
    }
  >;
  /** The latest day any source's data reaches (ISO date) */
  data_to?: string | null;
  /** The data release this pack shipped in (data-YYYY-MM), if any */
  data_release?: string | null;
  /** Areas in this build (43,914 for the UK; fewer in a demo cut) */
  lsoa_count?: number;
  /** A small cut of the full build (CI and quick starts): see `lix demo-data` */
  demo?: boolean;
  /** The councils a demo cut keeps, in the order they were asked for */
  demo_local_authorities?: string[];
  /** Checksums of the build's files, used to version their URLs */
  files?: Record<string, { sha256: string; bytes: number }>;
  /** Spearman correlations between scored indicators, ordered by theme */
  correlations?: {
    ids: string[];
    themes: string[];
    rho: (number | null)[][];
  } | null;
}

export interface ScoreData {
  n: number;
  codes: string[];
  msoa: string[];
  lad: string[];
  /** Nation letter per LSOA (E, W, S, N) */
  nation: string[];
  /** Harmonised urban | town | rural class, for like-for-like comparison */
  rucClass: string[];
  urban: boolean[];
  population: Float64Array;
  /** Indicator id → 0–100 score per LSOA (NaN when missing) */
  indicators: Record<string, Float64Array>;
  /** Indicator id → quality code per LSOA (index into manifest.quality_levels) */
  quality: Record<string, Uint8Array>;
  index: Map<string, number>;
}

/** Why the data is not here, by what there is to do about it. */
export class LoadError extends Error {
  constructor(
    message: string,
    /** The pack is of another layout, and the message says what to run · the app does not see
     * the data folder any more · the scores are whole and not the ones that the manifest is
     * about · they have the right length and cannot be read · anything else, which may pass */
    public readonly reason: "schema" | "replaced" | "mixed" | "damaged" | "other" = "other",
  ) {
    super(message);
    this.name = "LoadError";
  }
}

/**
 * Throws a message that says what to do when the data pack is from another layout: the
 * remedy depends on which is newer, since `make data-download` follows the checkout's
 * schema and would fetch the same newer pack again (#326).
 */
export function assertSchema(manifest: { schema_version?: number }): void {
  const found = manifest.schema_version ?? 1;
  if (found === SCHEMA_VERSION) return;
  if (found > SCHEMA_VERSION) {
    throw new LoadError(
      `Data pack schema v${found} is newer than this app reads (v${SCHEMA_VERSION}): ` +
        `update the app to the newest release (README.md, Upgrading), or take a pack of ` +
        `schema v${SCHEMA_VERSION} ` +
        `(make data-download DATA_TAG=<a data release of schema ${SCHEMA_VERSION}>)`,
      "schema",
    );
  }
  throw new LoadError(
    `Data pack schema v${found} is older than this app reads (v${SCHEMA_VERSION}): ` +
      "make down, make data-download, make up",
    "schema",
  );
}

/** Pauses before another try (ms). */
export const PAUSES = [1_000, 2_000, 4_000, 8_000];

/** Whether another try would bring the same: a pack of another layout, a file of another build,
 * or a damaged one that did not come from the browser's cache, as the first may have. */
const isFinal = (e: unknown, attempt: number) =>
  e instanceof LoadError && (e.reason === "schema" || e.reason === "mixed" || (e.reason === "damaged" && attempt > 0));

/** Does the work, and does it again after each pause while it fails. */
export async function persist<T>(work: (attempt: number) => Promise<T>, pauses: number[], signal?: AbortSignal): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await work(attempt);
    } catch (e) {
      if (signal?.aborted || attempt >= pauses.length || isFinal(e, attempt)) throw e;
      console.warn(`${e}; asking again`);
      await new Promise((r) => setTimeout(r, pauses[attempt]));
      if (signal?.aborted) throw e;
    }
  }
}

/** The manifest, asked for up to three times: nothing on the page works without it, and one
 * refused request ended the visit (#367). */
export function loadManifest(signal?: AbortSignal): Promise<Manifest> {
  return persist(
    async () => {
      // Always fresh: it says which build the other files belong to
      const res = await fetch(`${DATA_URL}/manifest.json`, { cache: "no-store", signal });
      // The API answers and has no pack to serve: a folder that was swapped under a running
      // container is still the old one, emptied, inside it
      if (res.status === 404) throw new LoadError("manifest.json: HTTP 404", "replaced");
      if (!res.ok) throw new LoadError(`manifest.json: HTTP ${res.status}`);
      const manifest = (await res.json()) as Manifest;
      // Some other JSON was called a pack of schema v1, with that one's remedy
      if (typeof manifest?.generated_at !== "string") throw new LoadError("manifest.json: not a manifest");
      assertSchema(manifest);
      return manifest;
    },
    PAUSES.slice(0, 2),
    signal,
  );
}

/** Whether a parquet file has both its ends: one that was cut short has lost the second. */
function isWhole(file: ArrayBuffer): boolean {
  const mark = (at: number) => String.fromCharCode(...new Uint8Array(file, at, 4));
  return file.byteLength > 8 && mark(0) === "PAR1" && mark(file.byteLength - 4) === "PAR1";
}

/**
 * The scores file, whole. It used to be read in seven ranges at a time, a few bytes apart,
 * and Chromium's cache in a private window gave some of them back empty on every visit but
 * the first, with the status and the length of a full reply (#500). The parquet reader takes
 * an empty range for columns without rows, so the map had measures with no data, or nothing.
 * Every column is needed anyway, and one reply has a length that the manifest knows.
 */
function fetchScores<T>(url: string, bytes: number | undefined, read: (file: ArrayBuffer) => Promise<T>, signal?: AbortSignal): Promise<T> {
  return persist(
    async (attempt) => {
      // After a first copy that was no good, not from the cache it may have come from. A
      // damaged one of the right length stayed there: "Try again" and a reload both found it
      const res = await fetch(url, { signal, cache: attempt ? "reload" : undefined });
      if (!res.ok) throw new LoadError(`scores.parquet: HTTP ${res.status}`);
      const file = await res.arrayBuffer();
      if (!isWhole(file)) throw new LoadError(`scores.parquet: ${file.byteLength} of ${bytes ?? "?"} bytes`);
      // Another download would bring the same 12 MB
      if (bytes && file.byteLength !== bytes) {
        throw new LoadError(`scores.parquet: ${file.byteLength} bytes, and the manifest is about one of ${bytes}`, "mixed");
      }
      try {
        return await read(file);
      } catch (e) {
        throw new LoadError(`scores.parquet can't be read: ${(e as Error)?.message ?? e}`, "damaged");
      }
    },
    PAUSES,
    signal,
  );
}

/** The file's columns by name. (As rows, of 241 columns each, they take five times as long to
 * read, a second for the whole of the UK and Ireland, and the page wants columns.) */
async function readColumns(file: ArrayBuffer): Promise<Record<string, ArrayLike<unknown>>> {
  const chunks: Record<string, ColumnData[]> = {};
  await parquetRead({ file, onChunk: (chunk) => void (chunks[chunk.columnName] ??= []).push(chunk) });
  return Object.fromEntries(
    Object.entries(chunks).map(([name, parts]) => [
      name,
      parts.length === 1
        ? parts[0].columnData
        : parts.sort((a, b) => a.rowStart - b.rowStart).flatMap((p) => Array.from(p.columnData as ArrayLike<unknown>)),
    ]),
  );
}

export async function loadScores(manifest: Manifest, signal?: AbortSignal): Promise<ScoreData> {
  // Each build's file has its own URL, so a copy kept from another build is never taken
  const { sha256, bytes } = manifest.files?.["scores.parquet"] ?? {};
  const url = `${DATA_URL}/scores.parquet${sha256 ? `?v=${sha256.slice(0, 16)}` : ""}`;
  return fetchScores(url, bytes, (file) => readScores(file, manifest), signal);
}

async function readScores(file: ArrayBuffer, manifest: Manifest): Promise<ScoreData> {
  const columns = await readColumns(file);
  const text = (name: string) => Array.from(columns[name]) as string[];
  const codes = text("lsoa21cd");
  const n = codes.length;
  const indicators: Record<string, Float64Array> = {};
  const quality: Record<string, Uint8Array> = {};
  const missing = Math.max(0, manifest.quality_levels.indexOf("missing"));
  // Context indicators ride along when the pack carries them (older packs do not)
  const context = (manifest.context_indicators ?? []).filter((id) => id in columns);
  for (const id of [...manifest.scored_indicators, ...context]) {
    const [scores, levels] = [columns[id], columns[`q__${id}`]];
    const col = new Float64Array(n);
    const q = new Uint8Array(n);
    for (let i = 0; i < n; i++) {
      const v = scores?.[i] as number;
      col[i] = v === MISSING_U16 || v == null ? NaN : v / 100;
      const code = levels?.[i];
      q[i] = code == null ? missing : Number(code);
    }
    indicators[id] = col;
    quality[id] = q;
  }
  return {
    n,
    codes,
    msoa: text("msoa21cd"),
    lad: text("lad_cd"),
    nation: text("nation"),
    rucClass: text("ruc_class"),
    urban: Array.from(columns.urban, Boolean),
    population: Float64Array.from(columns.population, Number),
    indicators,
    quality,
    index: new Map(codes.map((c, i) => [c, i])),
  };
}

/** The scores, with the manifest that they belong to: the one given, or a newer one when the
 * pack was replaced after that one was read. */
export async function loadBuild(manifest: Manifest, signal?: AbortSignal): Promise<{ manifest: Manifest; scores: ScoreData }> {
  try {
    return { manifest, scores: await loadScores(manifest, signal) };
  } catch (e) {
    if (!(e instanceof LoadError) || e.reason !== "mixed") throw e;
    const newer = await loadManifest(signal);
    if (sameScores(newer, manifest)) throw e;
    return { manifest: newer, scores: await loadScores(newer, signal) };
  }
}

/** Whether two manifests are about the same scores, by the file's checksum. */
export function sameScores(a: Manifest | null, b: Manifest | null): boolean {
  const sum = a?.files?.["scores.parquet"]?.sha256;
  return Boolean(sum) && sum === b?.files?.["scores.parquet"]?.sha256;
}

/**
 * The nations in this build for copy, grouped by country: a country whose every nation is
 * in reads by its name ("the UK", "Ireland", "the UK and Ireland"), a cut of one by its
 * nations ("England and Wales"). `name` translates a nation or country code (the
 * "Nations" catalogue: nation letters, "uk", "IE") and `list` joins names in the interface
 * language; without them the manifest's English names are used. `codes` names the
 * nations to describe instead of the build's.
 */
export function coverageName(
  manifest: Manifest | null | undefined,
  name?: (code: string) => string,
  list?: (names: string[]) => string,
  codes?: string[],
): string {
  const geo = manifest?.geography;
  const uk = name ? name("uk") : "the UK";
  if (!geo) return uk;
  const active = codes ?? geo.active;
  const countryOf = (c: string) => geo.nations[c]?.country ?? "UK";
  const parts: string[] = [];
  for (const country of [...new Set(active.map(countryOf))]) {
    const nations = active.filter((c) => countryOf(c) === country);
    const whole = geo.countries?.[country]?.nations ?? (country === "UK" ? ["E", "W", "S", "N"] : nations);
    if (whole.every((n) => nations.includes(n))) {
      const key = country === "UK" ? "uk" : country;
      parts.push(name ? name(key) : (geo.countries?.[country]?.short ?? country));
    } else {
      parts.push(...nations.map((c) => (name ? name(c) : (geo.nations[c]?.name ?? c))));
    }
  }
  if (parts.length === 0) return uk;
  if (parts.length === 1) return parts[0];
  if (list) return list(parts);
  return `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

/** The nations of the build (or `codes`) as a shape for the coverage phrases: a whole
 * UK, a whole Ireland, both, a single nation, England and Wales, or something else. */
export function coverageShape(
  manifest: Manifest | null | undefined,
  codes?: string[],
): "uk" | "I" | "uk_I" | "E_W" | string | null {
  const geo = manifest?.geography;
  if (!geo) return "uk";
  const active = codes ?? geo.active;
  if (active.length === 0) return "uk";
  const ukNations = geo.countries?.UK?.nations ?? ["E", "W", "S", "N"];
  const wholeUk = ukNations.every((n) => active.includes(n));
  const ireland = active.includes("I");
  if (wholeUk && ireland && active.length === ukNations.length + 1) return "uk_I";
  if (wholeUk && active.length === ukNations.length) return "uk";
  if (active.length === 1) return active[0];
  if (active.length === 2 && active.join("_") === "E_W") return "E_W";
  return null;
}

/**
 * The build's nations (`active`) with a value somewhere on a layer, when they are fewer than
 * all of them: domestic rates exist only in Northern Ireland, and neither it nor Ireland has
 * the schools theme. The legend and the hover name these as what a percentile compares
 * against (#136). Read from the values and not from the layer's id, so that it holds for a
 * theme and for the overall under any weights (#357). Null when every nation has one, and
 * when none has.
 */
export function nationsWithValues(values: Float64Array, nation: string[], active: string[]): string[] | null {
  const found = new Set<string>();
  for (let i = 0; i < values.length && found.size < active.length; i++) {
    if (!Number.isNaN(values[i])) found.add(nation[i]);
  }
  const covered = active.filter((n) => found.has(n));
  return covered.length && covered.length < active.length ? covered : null;
}

/** The councils of the demo dataset (each nation's demo_upper in config/nations.yaml) by
 * the city a visitor knows each as: a key of the catalogue's Demo.cities. */
const DEMO_CITIES = {
  E08000035: "leeds",
  E06000043: "brighton",
  W06000015: "cardiff",
  S12000036: "edinburgh",
  N09000003: "belfast",
  I06000007: "dublin",
} as const;

export type DemoCity = (typeof DEMO_CITIES)[keyof typeof DEMO_CITIES];

/**
 * The cities of a demo dataset with the council each one is, in the manifest's order:
 * what the search box names when a place is outside the demo and where the welcome card
 * offers to go (#239). None on a full build, and none on a cut with a council that has no
 * city here (`lix demo-data --lad …` takes any): naming the rest would leave it out.
 */
export function demoCities(manifest: Manifest | null | undefined): { council: string; city: DemoCity }[] {
  if (!manifest?.demo) return [];
  const councils = manifest.demo_local_authorities ?? [];
  const known = councils.filter((c): c is keyof typeof DEMO_CITIES => Object.hasOwn(DEMO_CITIES, c));
  if (known.length !== councils.length) return [];
  return known.map((council) => ({ council, city: DEMO_CITIES[council] }));
}

/** West, south, east, north around every nation in this build. */
export function activeBbox(
  manifest: Manifest,
): [number, number, number, number] {
  const geo = manifest.geography;
  const boxes = geo.active
    .map((c) => geo.nations[c]?.bbox)
    .filter((b): b is NationMeta["bbox"] => !!b);
  if (boxes.length === 0) {
    const all = Object.values(geo.countries).map((c) => c.bbox);
    return [
      Math.min(...all.map((b) => b[0])),
      Math.min(...all.map((b) => b[1])),
      Math.max(...all.map((b) => b[2])),
      Math.max(...all.map((b) => b[3])),
    ];
  }
  return [
    Math.min(...boxes.map((b) => b[0])),
    Math.min(...boxes.map((b) => b[1])),
    Math.max(...boxes.map((b) => b[2])),
    Math.max(...boxes.map((b) => b[3])),
  ];
}

export function scoredIndicators(manifest: Manifest): ScoredIndicator[] {
  const byId = new Map(manifest.indicators.map((i) => [i.id, i]));
  return manifest.scored_indicators.map((id) => {
    const i = byId.get(id)!;
    return { id, theme: i.theme, weight: i.weight, coverage: i.coverage };
  });
}

/** Nation → the base of its headline percentile ("all" or "nation"); "all" for a pack
 * made before nations could opt in. */
export function headlineWithin(manifest: Manifest | null | undefined): Record<string, "all" | "nation"> {
  return Object.fromEntries(
    Object.entries(manifest?.geography?.nations ?? {}).map(([code, n]) => [
      code,
      n.headline_within === "nation" ? "nation" : "all",
    ]),
  );
}

/** Nation → the themes it declares it cannot cover (manifest geography). */
export function themeGaps(manifest: Manifest): Record<string, string[]> {
  return Object.fromEntries(
    Object.entries(manifest.geography.nations).map(([code, n]) => [
      code,
      n.theme_gaps ?? [],
    ]),
  );
}
