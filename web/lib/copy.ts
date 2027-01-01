"use client";

/** Copy that depends on the data pack and the interface language. */
import { useLocale, useTranslations } from "next-intl";

import { useData } from "@/components/AppData";
import { type DemoCity, coverageName, coverageShape, demoCities } from "@/lib/data";
import { joinNames } from "@/lib/format";

type NationKey = "uk" | "IE" | "E" | "W" | "S" | "N" | "I";
type InKey = "in_uk" | "in_uk_I" | "in_I" | "in_E" | "in_W" | "in_S" | "in_N" | "in_E_W";
type OfKey = "of_uk" | "of_uk_I" | "of_I" | "of_E" | "of_W" | "of_S" | "of_N" | "of_E_W";

/** joinNames in the interface language. */
export function useListJoiner(): (names: string[]) => string {
  const t = useTranslations("Nations");
  const locale = useLocale();
  return (names) => joinNames(names, locale, t("and"));
}

/** "England and Wales", "the UK and Ireland" in the interface language: the nations of
 * the current data pack grouped by country, or the `codes` given (an indicator built for
 * one nation names that nation). */
export function useCoverageName(codes?: string[]): string {
  const { manifest } = useData();
  const t = useTranslations("Nations");
  const join = useListJoiner();
  const shape = coverageShape(manifest, codes);
  if (shape === "E_W") return t("E_W");
  return coverageName(manifest, (code) => t(code as NationKey), join, codes);
}

/** "in the UK" / "yng Nghymru" / "sa RA": the coverage with the preposition each language
 * needs before that noun (a nation's name mutates or takes a different word). With
 * `codes`, the phrase for those nations alone ("in Northern Ireland"). */
export function useCoverageIn(codes?: string[]): string {
  const { manifest } = useData();
  const t = useTranslations("Nations");
  const list = useCoverageName(codes);
  const shape = coverageShape(manifest, codes);
  if (shape) return t(`in_${shape}` as InKey);
  return `${t("in")} ${list}`;
}

/** The demo dataset's cities by the name each has in the interface language ("Caerdydd"
 * in Welsh), with the council each one is; none unless the build is the demo. */
export function useDemoCities(): { council: string; city: DemoCity; name: string }[] {
  const { manifest } = useData();
  const t = useTranslations("Demo");
  return demoCities(manifest).map((c) => ({ ...c, name: t(`cities.${c.city}`) }));
}

/** "of neighbourhoods in Wales", and in the demo "of the demo's areas in Wales": what the
 * percentile of a neighbourhood is among, in a nation or some of them, or in all of the build. */
export function useOfNeighbourhoods(): (coverageIn?: string) => string {
  const { manifest } = useData();
  const tn = useTranslations("Nations");
  const td = useTranslations("Demo");
  const all = useCoverageIn();
  return (coverageIn) => {
    if (!manifest?.demo) return tn("ofNeighbourhoods", { coverageIn: coverageIn ?? all });
    return coverageIn ? td("ofAreasIn", { coverageIn }) : td("ofAreas");
  };
}

/** "Leeds, Brighton, Cardiff, Edinburgh, Belfast and Dublin": the demo's cities as a
 * list in the interface language, or null when there are none to name. */
export function useDemoCityList(): string | null {
  const names = useDemoCities().map((c) => c.name);
  const join = useListJoiner();
  if (names.length === 0) return null;
  return names.length === 1 ? names[0] : join(names);
}

/** "of the UK" / "of Ireland" / "of the UK and Ireland": what a percentile compares
 * against, in the genitive each language needs. */
export function useCoverageOf(codes?: string[]): string {
  const { manifest } = useData();
  const t = useTranslations("Nations");
  const td = useTranslations("Demo");
  const list = useCoverageName(codes);
  const coverageIn = useCoverageIn(codes);
  const shape = coverageShape(manifest, codes);
  // The demo ranks its areas among themselves: "better than 31% of the UK and Ireland"
  // was said of a percentile among six cities (#239)
  if (manifest?.demo) return codes?.length ? td("ofAreasIn", { coverageIn }) : td("ofAreas");
  if (shape) return t(`of_${shape}` as OfKey);
  return `${t("of")} ${list}`;
}
