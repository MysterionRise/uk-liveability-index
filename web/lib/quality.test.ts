import { describe, expect, it } from "vitest";

import cy from "../messages/cy.json";
import en from "../messages/en.json";
import ga from "../messages/ga.json";
import gd from "../messages/gd.json";

// One label serves every measure with the flag: an Irish crime rate from a small Garda
// station, people per room in a Small Area of few homes, a price from a handful of sales
// (#338)
const SALES = { en: /sale|price/i, cy: /g?werth|pris/i, gd: /reic|prìs/i, ga: /díol|praghas/i };

describe("the note on a figure from few observations", () => {
  for (const [locale, messages] of Object.entries({ en, cy, gd, ga })) {
    it(`${locale} does not say it is about sales`, () => {
      expect(messages.Quality.low_n).toBeTruthy();
      expect(messages.Quality.low_n).not.toMatch(SALES[locale as keyof typeof SALES]);
    });
  }
});
