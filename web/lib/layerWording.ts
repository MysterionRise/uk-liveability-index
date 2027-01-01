/**
 * What the colours of a map layer mean, for the legend, the hover and the "Compare
 * against" hint (#335). Two things in the manifest decide it besides the layer's coverage:
 * a measure with `benchmark: nation` has a score that is already a rank within each area's
 * nation, and a measure with `role: context` is shown without counting toward any score,
 * so the map takes no view of which end is good.
 */
import { type Manifest, headlineWithin } from "./data";
import { pctRank } from "./format";
import type { Standing } from "./scoring";
import type { CompareWithin } from "./state";

export interface LayerReading {
  /** Every area is ranked within its own nation, whatever "Compare against" says */
  eachNation: boolean;
  /** What the areas at the top of the ramp are: better, or for a measure nobody judges the
   * ones where the figure is higher or lower (a lower figure can be the higher score) */
  top: "better" | "higher" | "lower";
  /** Areas with the full score have different figures: a station at 40 m, or at 800. So they are
   * not level in a text that speaks of the figure, as that of a measure nobody judges does (#680) */
  figuresDiffer: boolean;
}

export function layerReading(manifest: Manifest | null | undefined, layer: string | undefined): LayerReading {
  const id = layer?.startsWith("indicator:") ? layer.slice(10) : undefined;
  // One the pack has no column for (a diagnostic measure) is not what is drawn: the map
  // shows the overall in its place (useScores), and that is what the colours mean
  const drawn = manifest?.indicators.find(
    (i) => i.id === id && (manifest.scored_indicators.includes(i.id) || manifest.context_indicators?.includes(i.id)),
  );
  if (!manifest || !drawn) return { eachNation: false, top: "better", figuresDiffer: false };
  // A measure of one nation compares there by its coverage already ("in Northern Ireland")
  const covered = (manifest.geography?.active ?? []).filter((n) => drawn.coverage?.includes(n));
  return {
    eachNation: drawn.benchmark === "nation" && covered.length > 1,
    top: drawn.role !== "context" ? "better" : drawn.direction === "lower_better" ? "lower" : "higher",
    // (With a `good` of 0 the full score is for none at all, which is one figure)
    figuresDiffer: drawn.role === "context" && drawn.normalise === "threshold" && drawn.good !== 0,
  };
}

/** What the legend says the layer is compared against. */
export function legendBase(reading: LayerReading, compare: CompareWithin): CompareWithin | "eachNation" {
  return reading.eachNation ? "eachNation" : compare;
}

/** The nations whose areas the legend must say are ranked among themselves (#147), given
 * those with a value on the layer (null: every one of the build's). Beside no other nation
 * there is nothing to set apart: "in Ireland · Ireland: in Ireland" (#357). */
export function ownNations(manifest: Manifest | null | undefined, covered: string[] | null): string[] {
  const rules = headlineWithin(manifest);
  const nations = covered ?? manifest?.geography?.active ?? [];
  return nations.length > 1 ? nations.filter((n) => rules[n] === "nation") : [];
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

// Equals are told of where more than this % of the other areas are (`MANY_LEVEL` of the API)
const MANY_LEVEL = 10;

/** "Better than N%", and "level with N%" where that is more than a tenth (else 0): whole figures,
 * which with the share ahead make 100. By the middle of their equals two neighbourhoods in three
 * were "better than 66%" for nitrogen dioxide, with 33% behind them (#680). Of what was told
 * before (`better_than` and `level_with` of the API) it makes the same again. */
function told({ behind, level }: Standing): { pct: number; level: number } {
  const pct = pctRank(behind);
  const equal = Math.floor(behind + level + 0.5) - pct;
  return equal > MANY_LEVEL ? { pct, level: equal } : { pct: pctRank(behind + level / 2), level: 0 };
}

/**
 * The hover's sentence (a key of the "Map" catalogue) and its two figures for an area that
 * stands at `place` on the layer. With a `level`, `levelWith` goes after the sentence.
 * `ownHeadline`: the area's nation compares its areas among themselves by default (#147);
 * `limited`: the layer covers some of the build's nations;
 * `of`: a council's value is the mean of its small areas' percentiles and no rank among councils
 * (#358), and a neighbourhood's is its place among the neighbourhoods (#651).
 * The `of` keys take what the area is compared against as `of`: for a neighbourhood that is
 * `useOfNeighbourhoods` with its nation, or else with the nations of the layer.
 */
export function hoverWording(
  { eachNation, top, figuresDiffer }: LayerReading,
  place: Standing,
  compare: CompareWithin,
  { ownHeadline, limited, of }: { ownHeadline: boolean; limited: boolean; of: "small area" | "neighbourhood" | "council" },
): { key: HoverKey; pct: number; level: number; ownNation: boolean } {
  const named = of === "neighbourhood";
  const ownNation = eachNation || (compare === "uk" && ownHeadline) || (compare === "nation" && named);
  const against = ownNation ? "of" : compare !== "uk" ? compare : limited && !named ? "in" : "of";
  const { behind, level } = figuresDiffer ? { behind: place.behind + place.level / 2, level: 0 } : place;
  return {
    key: HOVER[`${top === "better" ? "better" : "figure"}${of === "council" ? "Average" : ""}`][against],
    ...told(top === "lower" ? { behind: 100 - behind - level, level } : { behind, level }),
    ownNation,
  };
}
