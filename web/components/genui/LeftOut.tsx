"use client";

import { useTranslations } from "next-intl";

import { useListJoiner } from "@/lib/copy";
import { useLabels } from "@/lib/labels";

const LINE = "mb-1 text-[10px] text-[var(--text-muted)]";

/** The line under a theme's score that is without some of the theme's measures: health was 100
 * in Portlaoise, where the map has no GP practice, and nothing said what it was 100 of (#524).
 * And one for each that only some small areas of a neighbourhood have no figure for, with the
 * share of the residents, 0–1, who live there (#256). */
export function LeftOut({ measures, inPart = {} }: { measures: string[] | undefined; inPart?: Record<string, number> }) {
  const t = useTranslations("Profile");
  const labels = useLabels();
  const join = useListJoiner();
  return (
    <>
      {measures && measures.length > 0 && (
        <p className={LINE} data-testid="left-out">{t("leftOut", { measures: join(measures.map(labels.indicator)) })}</p>
      )}
      {Object.entries(inPart).map(([id, share]) => (
        <p key={id} className={LINE} data-testid="left-out">
          {/* Some of them have a figure, so it is never all */}
          {t("leftOutPart", { measure: labels.indicator(id), share: Math.min(Math.round(share * 100), 99) })}
        </p>
      ))}
    </>
  );
}
