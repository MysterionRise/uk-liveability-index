"use client";

import { useTranslations } from "next-intl";

import { useData } from "@/components/AppData";
import type { NotChecked as Entry } from "@/lib/contracts.gen";
import { useListJoiner } from "@/lib/copy";
import { coverageShape } from "@/lib/data";
import { useLabels } from "@/lib/labels";

/** A line for each thing that was asked of a ranking and could not be checked, with the reason
 * and the closest measure there is: "Not checked: “Typical house price” is not available in
 * Ireland." Without it the list reads as if every area on it met what was asked (#489). */
export function NotChecked({ entries }: { entries: Entry[] | undefined }) {
  const { manifest } = useData();
  const t = useTranslations("Ranked.notChecked");
  const tw = useTranslations("Weights");
  const nations = useTranslations("Nations");
  const labels = useLabels();
  const join = useListJoiner();

  /** The measure in the page's language; the API's English for one the page has no words for */
  const name = (measure: string, english: string) => {
    if (measure === "overall") return tw("overall");
    const [kind, id] = measure.split(":", 2);
    const label = kind === "theme" ? labels.theme(id) : labels.indicator(id);
    return label === id ? english : label;
  };
  // What is no measure stands in the words it was asked in, which can be an id the model made up
  const asked = (words: string) => words.replace(/^(indicator|theme):/, "").replace(/_/g, " ");
  // Each nation with its own preposition: Welsh has "yng Nghymru ac yn yr Alban"
  const where = (codes: string[]) => {
    const shape = coverageShape(manifest, codes);
    return shape ? nations(`in_${shape}` as "in_uk") : join(codes.map((c) => nations(`in_${c}` as "in_E")));
  };

  return entries?.map((n, i) => (
    <p key={i} className="mb-1 text-xs text-[var(--text-secondary)] [overflow-wrap:anywhere]" data-testid="not-checked">
      {t(n.reason, {
        label: n.measure ? name(n.measure, n.label) : asked(n.asked),
        where: where(n.nations ?? []),
      })}
      {n.instead && ` ${t("closest", { label: name(n.instead.measure, n.instead.label) })}`}
    </p>
  ));
}
