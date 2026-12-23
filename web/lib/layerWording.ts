/**
 * What the colours of a map layer mean, for the legend, the hover and the "Compare
 * against" hint (#335). Two things in the manifest decide it besides the layer's coverage:
 * a measure with `benchmark: nation` has a score that is already a rank within each area's
 * nation, and a measure with `role: context` is shown without counting toward any score,
 * so the map takes no view of which end is good.
 */
import type { Manifest } from "./data";
import { pctRank } from "./format";
import type { CompareWithin } from "./state";

export interface LayerReading {
  /** Every area is ranked within its own nation, whatever "Compare against" says */
  eachNation: boolean;
  /** What the areas at the top of the ramp are: better, or for a measure nobody judges the
   * ones where the figure is higher or lower (a lower figure can be the higher score) */
  top: "better" | "higher" | "lower";
}

export function layerReading(manifest: Manifest | null | undefined, layer: string | undefined): LayerReading {
  const info = layer?.startsWith("indicator:") ? manifest?.indicators.find((i) => i.id === layer.slice(10)) : undefined;
  if (!manifest || !info) return { eachNation: false, top: "better" };
  // A measure of one nation compares there by its coverage already ("in Northern Ireland")
  const covered = (manifest.geography?.active ?? []).filter((n) => info.coverage?.includes(n));
  return {
    eachNation: info.benchmark === "nation" && covered.length > 1,
    top: info.role !== "context" ? "better" : info.direction === "lower_better" ? "lower" : "higher",
  };
}

/** What the legend says the layer is compared against. */
export function legendBase(reading: LayerReading, compare: CompareWithin): CompareWithin | "eachNation" {
  return reading.eachNation ? "eachNation" : compare;
}

type End = { word: "worse" | "better" | "lower" | "higher"; percentile: 0 | 100 };

/** The ends of the ramp, left to right, with the percentile the hover would give there. */
export function legendEnds({ top }: LayerReading): [End, End] {
  if (top === "lower") return [{ word: "higher", percentile: 100 }, { word: "lower", percentile: 0 }];
  return [
    { word: top === "higher" ? "lower" : "worse", percentile: 0 },
    { word: top, percentile: 100 },
  ];
}

/** The hover's sentences, by what the area is compared against. Written out, so that
 * i18n-check finds each one in use. */
const HOVER = {
  better: { of: "hover", in: "hoverIn", nation: "hoverNation", urban_rural: "hoverUrbanRural" },
  figure: { of: "higher", in: "higherIn", nation: "higherNation", urban_rural: "higherUrbanRural" },
  betterAverage: {
    of: "hoverAverage",
    in: "hoverAverageIn",
    nation: "hoverAverageNation",
    urban_rural: "hoverAverageUrbanRural",
  },
  figureAverage: {
    of: "higherAverage",
    in: "higherAverageIn",
    nation: "higherAverageNation",
    urban_rural: "higherAverageUrbanRural",
  },
} as const;

type Sentences = (typeof HOVER)[keyof typeof HOVER];
export type HoverKey = Sentences[keyof Sentences];

/**
 * The hover's sentence (a key of the "Map" catalogue) and its percentile for an area at
 * `value` on the layer. `ownHeadline`: the area's nation compares its areas among
 * themselves by default (#147); `limited`: the layer covers some of the build's nations;
 * `average`: the area is a council or a neighbourhood, whose value is the mean of its small
 * areas' percentiles and no rank among councils (#358).
 * The `of` keys take what the area is compared against as `of`.
 */
export function hoverWording(
  { eachNation, top }: LayerReading,
  value: number,
  compare: CompareWithin,
  { ownHeadline, limited, average }: { ownHeadline: boolean; limited: boolean; average: boolean },
): { key: HoverKey; pct: number; ownNation: boolean } {
  const ownNation = eachNation || (compare === "uk" && ownHeadline);
  const against = ownNation ? "of" : compare !== "uk" ? compare : limited ? "in" : "of";
  return {
    key: HOVER[`${top === "better" ? "better" : "figure"}${average ? "Average" : ""}`][against],
    pct: pctRank(top === "lower" ? 100 - value : value),
    ownNation,
  };
}
