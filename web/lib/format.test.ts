import { describe, expect, it } from "vitest";

import { formatValue, joinNames, unitSuffix } from "./format";

describe("joinNames", () => {
  it("has 'a Chymru' in Welsh, and leaves other names as they are", () => {
    const welsh = (...names: string[]) => joinNames(names, "cy-GB", "a");
    expect(welsh("Lloegr", "Cymru")).toBe("Lloegr a Chymru");
    expect(welsh("Gogledd Iwerddon", "Lloegr", "Cymru")).toBe("Gogledd Iwerddon, Lloegr a Chymru");
    expect(welsh("Cymru", "Lloegr")).toBe("Cymru a Lloegr");
    expect(welsh("Lloegr", "yr Alban")).toBe("Lloegr a'r Alban");
    expect(welsh("Lloegr", "Iwerddon")).toBe("Lloegr ac Iwerddon");
    expect(welsh("Leeds", "Calderdale")).toBe("Leeds a Calderdale");
    expect(joinNames(["Sasainn", "Cymru"], "gd", "agus")).toBe("Sasainn agus Cymru");
  });
});

describe("formatValue", () => {
  it("formats money, distance and percentages", () => {
    expect(formatValue(305000, "£")).toBe("£305,000");
    expect(formatValue(944, "metres")).toBe("944 m");
    expect(formatValue(1450, "metres")).toBe("1.4 km");
    expect(formatValue(33.2, "% of homes")).toBe("33%");
    expect(formatValue(null, "£")).toBe("–");
  });

  it("shows rates as percentages and 0–1 indices out of 10", () => {
    expect(formatValue(0.184, "rate")).toBe("18%");
    expect(formatValue(0.68, "index 0–1")).toBe("6.8/10");
    expect(formatValue(0.7, "quality 0–1")).toBe("7/10");
    expect(formatValue(0.75, "rating 0–1 (Good = 0.75)")).toBe("7.5/10");
  });
});

describe("a monthly rent", () => {
  it("prints as pounds, and the unit after it says a month, not a year", () => {
    expect(formatValue(1406.4, "£ a month")).toBe("£1,406");
    expect(unitSuffix("£ a month", "£ a month")).toBe("a month");
    expect(unitSuffix("gbp_month", "£ y mis")).toBe("y mis");
    expect(unitSuffix("£ a year", "£ a year")).toBe("a year");
  });
});

describe("formatValue for people per room", () => {
  it("keeps two decimals, from the English unit or its code", () => {
    expect(formatValue(0.4651, "people per room")).toBe("0.47");
    expect(formatValue(0.4651, "people_per_room")).toBe("0.47");
    expect(formatValue(1.1, "people per room")).toBe("1.10");
  });
});

describe("formatValue never prints a negative zero", () => {
  it("rounds tiny negatives to 0", () => {
    expect(formatValue(-6.5e-15, "hectares")).toBe("0.0");
    expect(formatValue(-0.04, "km")).toBe("0.0");
  });
});

describe("formatValue is the only rounding that decides a digit (#354)", () => {
  it("prints the API's six significant figures as it prints the stored value", () => {
    // stored value, as every result sends it, unit code, what the page prints
    const cases: [number, number, string, string][] = [
      [0.7545126353790613, 0.754513, "people_per_room", "0.75"],
      [1.7482517482517483, 1.74825, "pct", "1.7%"],
      [4.94752623688156, 4.94753, "pct", "4.9%"],
      [16.74686736842105, 16.7469, "ugm3", "16.7"],
      [888.497139532541, 888.497, "metres", "888 m"],
      [0.14511586029247928, 0.145116, "index", "1.5/10"],
      [212336.49578081068, 212336.496, "gbp", "£212,336"],
    ];
    for (const [stored, sent, unit, text] of cases) {
      expect(formatValue(stored, unit)).toBe(text);
      expect(formatValue(sent, unit)).toBe(text);
    }
  });
});
