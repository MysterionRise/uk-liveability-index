import { readFileSync } from "node:fs";
import path from "node:path";
import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { Manifest } from "@/lib/data";
import { unitSuffix } from "@/lib/format";
import { labelsFor } from "@/lib/labels";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { ValueWithUnit } from "./ui";

const manifest: Manifest = JSON.parse(readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"));
vi.mock("@/components/AppData", () => ({ useData: () => ({ manifest }), useLiveability: () => ({ state: { profile: null, preset: "balanced" } }) }));

const LANGUAGES = { en, cy, gd, ga };
/** One measure of each unit. */
const UNITS = [...new Map(manifest.indicators.map((i) => [i.unit, i])).values()];

/** What a screen reader reads and a copy has: the text alone, without the tags. */
const text = (locale: string, messages: object, { id, unit }: { id: string; unit: string }) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(ValueWithUnit, { value: 3.4, id, unit })),
  ).split(/<[^>]*>/).join("").replaceAll("&#x27;", "'");

describe("a figure and its unit", () => {
  it.each(Object.entries(LANGUAGES))("have a space between them in the text, whatever the unit (%s)", (locale, messages) => {
    const labels = labelsFor(manifest, locale);
    for (const measure of UNITS) {
      const said = text(locale, messages, measure);
      // "3.4 per 1,000 residents a year", "£3 a month", "3.4%", "34/10", and a class: "Good (3.4)"
      expect(said, measure.unit).toMatch(/^(£?[\d.,]+(%|\/10)?( \S.*)?|\p{L}[^(]* \(3[.,]4\))$/u);
      expect(said.endsWith(unitSuffix(measure.unit, labels.unit(measure.id))), said).toBe(true);
    }
  });

  it("read as they are said", () => {
    const of = (id: string) => manifest.indicators.find((i) => i.id === id)!;
    expect(text("en", en, of("crime_burglary"))).toBe("3.4 per 1,000 residents a year");
    expect(text("en", en, of("private_rent"))).toBe("£3 a month");
    expect(text("en", en, of("bathing_water_class"))).toBe("Good (3.4)");
    expect(text("cy", cy, of("crime_burglary"))).toBe("3.4 fesul 1,000 o drigolion y flwyddyn");
  });
});
