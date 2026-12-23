"use client";

import { useTranslations } from "next-intl";

import { useListJoiner } from "@/lib/copy";
import { useLabels } from "@/lib/labels";

/** A line for each nation whose overall leaves out themes that another's on the same card has:
 * "Ireland: the overall leaves out Schools & childcare and Housing & affordability" (#410).
 * Nothing where the overalls all rest on the same themes. */
export function OverallExcludes({ excludes }: { excludes: Record<string, string[]> | undefined }) {
  const t = useTranslations("Comparison");
  const nations = useTranslations("Nations");
  const labels = useLabels();
  const join = useListJoiner();
  return Object.entries(excludes ?? {}).map(([nation, themes]) => (
    <p key={nation} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="overall-excludes">
      {t("overallExcludes", {
        nation: nations.has(nation as never) ? nations(nation as never) : nation,
        themes: join(themes.map(labels.theme)),
      })}
    </p>
  ));
}
