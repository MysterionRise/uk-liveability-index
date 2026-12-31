"use client";

import { useConfigureSuggestions } from "@copilotkit/react-core/v2";
import { useLocale, useTranslations } from "next-intl";
import { type HTMLAttributes, forwardRef, useId, useMemo } from "react";

import { useData, useLiveability } from "@/components/AppData";
import { overallOf } from "@/lib/areas";
import { formatValue } from "@/lib/format";
import { useSavedFacts } from "@/lib/savedFacts";

const EXAMPLES = ["family", "pubs", "compare", "explain"] as const;

/** What a conversation can begin with: questions about the area that is open, and four examples
 * where none is (#407). `asks`: a model answers, and nothing has been asked yet. Without a
 * model the four examples are all that has an answer. Gives back what the suggestions are. */
export function useSuggestions(asks: boolean): string {
  const t = useTranslations("SidePanel");
  const ta = useTranslations("SidePanel.aboutArea");
  const locale = useLocale();
  const { state } = useLiveability();
  const { manifest, scores } = useData();
  const { preset, theme_weights, indicator_weights } = state;

  const code = asks ? state.map.selected : null;
  const facts = useSavedFacts(code ? [code] : []);
  const area = code ? facts(code) : undefined;

  const score = useMemo(() => {
    if (!code || !manifest || !scores) return null;
    return overallOf([code], { preset, theme_weights, indicator_weights }, manifest, scores).get(code)?.toFixed(0) ?? null;
  }, [code, preset, theme_weights, indicator_weights, manifest, scores]);

  const suggestions = useMemo(() => {
    if (!area) return EXAMPLES.map((k) => ({ title: t(`suggestions.${k}Title`), message: t(`suggestions.${k}Message`) }));
    const { name, price } = area;
    return [
      ...(score ? [{ title: ta("why", { score }), message: ta("askWhy", { name, score }) }] : []),
      { title: ta("near"), message: ta("askNear", { name }) },
      // No prices are published for Ireland's areas
      ...(score && price != null
        ? [{ title: ta("cheaper"), message: ta("askCheaper", { name, score, price: formatValue(price, "£", locale) }) }]
        : []),
    ];
  }, [area, score, t, ta, locale]);
  useConfigureSuggestions({ suggestions, available: "before-first-message" }, [suggestions]);
  return area?.title ?? t("examples");
}

/** The suggestions under a line that says what they are, which names them for a screen reader. */
export const SuggestionList = forwardRef<HTMLDivElement, HTMLAttributes<HTMLDivElement>>(function SuggestionList(
  { "aria-label": what, className, children, ...rest },
  ref,
) {
  const id = useId();
  return (
    <div
      {...rest}
      ref={ref}
      data-copilotkit
      data-testid="copilot-suggestions"
      role="group"
      aria-labelledby={id}
      className={`pointer-events-none flex flex-wrap items-center gap-1.5 pr-4 sm:gap-2 ${className ?? ""}`}
    >
      <p id={id} className="w-full text-xs text-[var(--text-secondary)]">
        {what}
      </p>
      {children}
    </div>
  );
});
