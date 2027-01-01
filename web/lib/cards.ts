/** What the assistant's cards show, worked out apart from their markup so it can be tested. */
import type { AreaProfile, Comparison, IndicatorValue, RankedArea, RankResult } from "./contracts.gen";
import { headlineWithin, type Manifest } from "./data";
import type { LiveabilityState } from "./state";

/** The rows of a comparison that the areas' nations do not measure alike, in the card's
 * order, each with the API's note on why: the card marks these and no others (#332). */
export function acrossNations(comparison: Pick<Comparison, "indicator_labels" | "across_nations">): { id: string; note: string }[] {
  const notes = comparison.across_nations ?? {};
  return Object.keys(comparison.indicator_labels)
    .filter((id) => notes[id])
    .map((id) => ({ id, note: notes[id] }));
}

/** The measures that a theme's score of an area in a comparison is without, for want of a
 * figure there, each with the share of the area's residents, 0–1, that it is missing for. */
export function leftOutOf(
  comparison: Pick<Comparison, "areas">,
  themeOf: (indicator: string) => string | undefined,
): { code: string; area: string; theme: string; id: string; share: number }[] {
  return comparison.areas.flatMap((a) =>
    Object.entries(a.left_out ?? {}).flatMap(([id, share]) => {
      const theme = themeOf(id);
      return theme ? [{ code: a.code, area: a.name, theme, id, share }] : [];
    }),
  );
}

/** The measures that scores on a ranking are without, each with the mark that its rows have
 * and, in per cent, the least and the most of a row's residents it is missing for. One
 * measure has an asterisk; of several, each has a number as well (#536). */
export function withoutOnTheList(results: Pick<RankedArea, "left_out">[]): { id: string; mark: string; least: number; most: number }[] {
  const ids = [...new Set(results.flatMap((r) => Object.keys(r.left_out ?? {})))];
  return ids.map((id, i) => {
    const shares = results.flatMap((r) => r.left_out?.[id] ?? []).map((share) => Math.round(share * 100));
    return { id, mark: ids.length > 1 ? `*${i + 1}` : "*", least: Math.min(...shares), most: Math.max(...shares) };
  });
}

/** A ranking by one measure that leaves areas off with exactly the last row's figure: how
 * many have it and how many of them are listed; null when it leaves none off. Both are the
 * API's: the rows show rounded figures, which cannot tell a tie from a near miss (#334). */
export function tieAtTheCut(result: Pick<RankResult, "tied_with_last" | "tied_listed">): { tied: number; listed: number } | null {
  if (result.tied_with_last == null || result.tied_listed == null) return null;
  return { tied: result.tied_with_last, listed: result.tied_listed };
}

/** The explainer's score cell. A measure the card calls "(not scored)" has none: the API's
 * 0–100 rank beside it was read as one (#411). */
export function explainerScore(indicator: Pick<IndicatorValue, "role" | "score">): string {
  if (indicator.role === "context") return "";
  return indicator.score?.toFixed(0) ?? "–";
}

/** Each row's bar in a ranking, 0–100% of the track, in the order of the figures beside
 * them: a score as it is, a measure's figure as its share of the largest listed. The bar
 * was the measure's 0–100 score, which a list ordered by the figure does not follow and a
 * context measure does not have (#411). No bars (null) where a figure is below zero, which
 * a length cannot show. */
export function rankBars(result: Pick<RankResult, "sort_by" | "results">): number[] | null {
  const byOverall = !result.sort_by || result.sort_by === "overall";
  const figures = result.results.map((r) => (byOverall ? r.overall : r.sort_value) ?? 0);
  if (byOverall || result.sort_by?.startsWith("theme:")) return figures;
  if (figures.some((v) => v < 0)) return null;
  const largest = Math.max(...figures);
  return figures.map((v) => (largest > 0 ? (v / largest) * 100 : 0));
}

/** Whether an area's card compares it within its nation: by the reader's choice, or because
 * that nation's headline does (#147). An area with no percentile does not say which its
 * headline takes, and its nation's rule in the manifest does. */
export function comparesWithinNation(
  compareWithin: LiveabilityState["compare_within"],
  profile: Pick<AreaProfile, "nation" | "percentile_within">,
  manifest: Manifest | null | undefined,
): boolean {
  if (compareWithin !== "uk") return compareWithin === "nation";
  return (profile.percentile_within ?? headlineWithin(manifest)[profile.nation]) === "nation";
}

type CoversKey = "covers" | "coversPart" | "councilInPart" | "councilPartlyIn" | "partRanked" | "partInside" | "countyOf" | "countiesOf";
type Say = (key: CoversKey, values: Record<string, string | number>) => string;
type Join = (names: string[]) => string;

// Up to this many councils are named on the line; more are counted there and named in a fold
const NAMED_ON_THE_LINE = 3;

/** Counties that can have their council's name: "the rest of Moray is in Moray". */
function counties(names: string[], t: Say, join: Join): string {
  if (names.length > 1) return t("countiesOf", { counties: join(names) });
  return /^County\b/.test(names[0] ?? "") ? names[0] : t("countyOf", { county: names[0] ?? "" });
}

/** What a county's ranking took in, in words (#413): a line for under the title, every
 * council's name (null when the line has them), and a sentence for each council that is only
 * partly inside. Null when the ranking was of no county. The names are set apart by dots:
 * "Kingston upon Hull, City of" has a comma of its own. */
export function coversWords(
  { covers, level }: Pick<RankResult, "covers" | "level">,
  t: Say,
  join: Join,
): { line: string; names: string | null; parts: string[] } | null {
  if (!covers?.length) return null;
  const divided = covers.filter((c) => c.part);
  const count = t("covers", { count: covers.length });
  const line = divided.length ? t("coversPart", { covers: count, part: divided.length }) : count;
  const names = covers.map((c) => (c.part ? t("councilInPart", { council: c.name }) : c.name)).join(" · ");
  const short = covers.length <= NAMED_ON_THE_LINE;
  return {
    line: short ? `${line}: ${names}` : line,
    names: short ? null : names,
    // A ranking of councils gives each one's average over all of its areas, the ones outside
    // the county included; a neighbourhood that crosses the edge is likewise ranked whole
    parts: divided.map(({ name, part }) =>
      t(level === "lad" ? "partInside" : "partRanked", { council: name, inside: join(part!.inside), outside: counties(part!.outside, t, join) }),
    ),
  };
}

/** The council under a ranking's row, marked where the county's edge divides it:
 * "Stockton-on-Tees" in a list of Yorkshire looked like a mistake (#413). It speaks of the
 * council: the row itself can be a neighbourhood that lies mostly across the edge. */
export function rowCouncil(covers: RankResult["covers"], row: Pick<RankedArea, "local_authority">, t: Say, join: Join): string {
  const part = covers?.find((c) => c.name === row.local_authority)?.part;
  return part ? t("councilPartlyIn", { council: row.local_authority, counties: join(part.inside) }) : row.local_authority;
}

/** The words of a text and what is between them, each on a line of its own */
const wordsOf = (text: string) => `\n${text.split(/([^\p{L}\p{N}])/u).join("\n")}\n`;

/** An area's name with its council, unless the name has it already ("Leeds", "Leeds 044A"). By
 * whole words: Arundel does not name its council, Arun (#603). */
export function withCouncil(name: string, council: string | null | undefined): string {
  return council && !wordsOf(name).includes(wordsOf(council)) ? `${name}, ${council}` : name;
}
