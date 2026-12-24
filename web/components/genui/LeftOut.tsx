"use client";

import { useTranslations } from "next-intl";

import { useListJoiner } from "@/lib/copy";
import { useLabels } from "@/lib/labels";

/** The line under a theme's score that is without some of the theme's measures: health was 100
 * in Portlaoise, where the map has no GP practice, and nothing said what it was 100 of (#524). */
export function LeftOut({ measures }: { measures: string[] | undefined }) {
  const t = useTranslations("Profile");
  const labels = useLabels();
  const join = useListJoiner();
  if (!measures?.length) return null;
  return (
    <p className="mb-1 text-[10px] text-[var(--text-muted)]" data-testid="left-out">
      {t("leftOut", { measures: join(measures.map(labels.indicator)) })}
    </p>
  );
}
