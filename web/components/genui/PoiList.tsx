"use client";

import { useLocale, useTranslations } from "next-intl";

import { useLiveability } from "@/components/AppData";
import { Card, Muted, formatValue } from "@/components/ui";
import type { HygieneCounts, PoiResult } from "@/lib/contracts.gen";
import { useCoverageIn } from "@/lib/copy";

// The widest search the API makes (pois.MAX_KM): from here "a larger radius" is no advice
const WIDEST_KM = 20;

export function PoiList({ result }: { result: PoiResult }) {
  const { update } = useLiveability();
  const t = useTranslations("Poi");
  const locale = useLocale();
  // Every category the pack serves has a title in the catalogue; a new one reads as its id
  const title = t.has(`titles.${result.category}`)
    ? t(`titles.${result.category}` as never)
    : result.category.replaceAll("_", " ");
  // The list is the nearest few: a bare count of its rows read as all there are
  const shown = result.pois.length;
  const subtitle =
    result.within > shown
      ? t("foundOf", { count: shown, total: result.within, km: result.max_km })
      : t("found", { count: shown });
  // The nations in the circle that the index has no such places for, in place of advice to
  // search wider. Of pubs it lacks only the ratings
  const lacking = result.not_covered ?? [];
  const where = useCoverageIn(lacking.length ? lacking : undefined);
  const kind = result.category === "well_run_pub" ? "notRated" : shown ? "notCoveredPart" : "notCovered";
  const said = lacking.length
    ? t(kind, { where })
    : shown === 0 && (result.max_km < WIDEST_KM ? t("none") : t("noneAtAll", { km: result.max_km }));
  // How many of the pubs are well run, of all in the radius and of the few listed: the reply gives
  // these numbers, and the rows show only the second (#686)
  const { all_within: all, listed } = result.ratings ?? {};
  const counts = (c: HygieneCounts) => t("hygieneCounts", { well: c.well_run, lower: c.rated_lower, none: c.no_rating });
  const ofListed = listed && result.within > shown ? ` ${t("hygieneListed", { count: shown, counts: counts(listed) })}` : "";
  const ofAll = all && t("hygieneAll", { total: result.within, counts: counts(all) });
  const rated = all?.no_rating === result.within ? t("noneRated") : ofAll && ofAll + ofListed;
  const sources = [...new Set(result.pois.map((p) => `${p.source} (${p.licence})`))];

  // A school's phase is an English key in the data; the catalogue words it
  function phase(d: Record<string, unknown>): string {
    if (typeof d.phase !== "string") return "";
    const key = `phases.${d.phase.toLowerCase().replace(/[^a-z0-9]+/g, "_")}` as never;
    return t.has(key) ? ` · ${t(key)}` : "";
  }

  function detailLine(category: string, d: Record<string, unknown>, name: string | null): string {
    if (category.includes("pub") && d.rating != null) {
      return `${t("hygiene", { rating: String(d.rating) })}${d.real_ale === "yes" ? ` · ${t("realAle")}` : ""}`;
    }
    if (category.includes("school") && typeof d.quality === "number") {
      return `${t("inspection", { score: (d.quality * 100).toFixed(0) })}${phase(d)}`;
    }
    // The brand, when it is not the name again ("Boots / Boots")
    if (typeof d.brand === "string" && d.brand !== name) return d.brand;
    return "";
  }

  return (
    <Card testId="poi-list" title={t("near", { title, place: result.origin_label })} subtitle={subtitle}>
      {said && <p className="text-xs text-[var(--text-secondary)]">{said}</p>}
      {rated && <p className="text-xs text-[var(--text-secondary)]" data-testid="poi-ratings">{rated}</p>}
      <ul className="divide-y divide-[var(--border)]">
        {result.pois.map((p, i) => (
          <li key={`${p.name}-${i}`}>
            <button
              className="flex w-full items-baseline justify-between gap-2 py-1.5 text-left hover:bg-[var(--hover)]"
              onClick={() =>
                update((s) => ({
                  ...s,
                  map: {
                    ...s.map,
                    // This list's markers: a later answer has taken them off, or put on its own
                    pois: result.pois,
                    bbox: [p.point.lon - 0.006, p.point.lat - 0.004, p.point.lon + 0.006, p.point.lat + 0.004],
                  },
                }))
              }
            >
              <span className="min-w-0">
                <span className="block truncate font-medium">{p.name ?? t("unnamed")}</span>
                <span className="block truncate text-xs text-[var(--text-secondary)]">{detailLine(result.category, p.detail ?? {}, p.name ?? null)}</span>
              </span>
              <span className="shrink-0 text-xs tabular-nums text-[var(--text-secondary)]">{formatValue(p.distance_m, "metres", locale)}</span>
            </button>
          </li>
        ))}
      </ul>
      {sources.length > 0 && <Muted>{t("note", { sources: sources.join("; ") })}</Muted>}
    </Card>
  );
}
