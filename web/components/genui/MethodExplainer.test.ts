import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { Explanation } from "@/lib/contracts.gen";
import en from "@/messages/en.json";

import { MethodExplainer } from "./MethodExplainer";

vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: null }),
  useLiveability: () => ({ state: { profile: null, preset: "balanced" } }),
}));

describe("the larger place an explanation is of one small area of", () => {
  const line = (resolved_from: object | null, level?: string) => {
    const explanation = {
      level,
      lsoa21cd: "W01000597", name: "Pembrokeshire 002E", preset: "balanced", overall: 55, overall_percentile: 40, resolved_from, contributions: [], caveats: [], sources: [],
    } as unknown as Explanation;
    const html = renderToStaticMarkup(
      createElement(NextIntlClientProvider, { locale: "en", messages: en, timeZone: "Europe/London" } as never, createElement(MethodExplainer, { explanation })),
    );
    return html.match(/data-testid="resolved-from">([^<]*)</)?.[1];
  };
  const fishguard = { kind: "msoa", code: "W02000127", name: "Fishguard", overall: 50.3 };

  it("goes by the name that was asked for, and its own after it (#353)", () => {
    expect(line({ ...fishguard, asked_for: "Newport" })).toBe("This is one small area of Newport. Fishguard scores 50 as a whole.");
  });

  it("is said once where that is the name asked for, and not at all of a small area", () => {
    for (const same of [{}, { asked_for: null }]) {
      expect(line({ ...fishguard, ...same })).toBe("This is one small area of Fishguard, which scores 50 as a whole.");
    }
    expect(line({ kind: "postcode_district", code: "LS6", name: "LS6", overall: null })).toBe("This is one small area of LS6.");
    expect(line(null)).toBeUndefined();
  });

  it("is not said of a neighbourhood's own explanation, which names a place of another name (#256)", () => {
    expect(line({ kind: "place", code: "W02000127", name: "Newport", overall: null }, "msoa")).toBe("The centre of Newport is in this neighbourhood.");
    expect(line(null, "msoa")).toBeUndefined();
  });
});
