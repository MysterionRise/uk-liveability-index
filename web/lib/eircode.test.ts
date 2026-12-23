import { describe, expect, it } from "vitest";

import { looksLikeEircode } from "./eircode";

describe("looksLikeEircode", () => {
  it("knows an Eircode, its routing key alone and Dublin's old districts", () => {
    for (const text of ["D02 X285", "d02x285", "A65 F4E2", "D6W XK28", "D02", "T12", "D6W", "D6"]) {
      expect(looksLikeEircode(text), text).toBe(true);
    }
  });

  it("leaves a British postcode, a part of one and a name alone", () => {
    for (const text of ["LS6 3AA", "LS6", "LS6 3", "M1 1AE", "E1", "E1W", "EC1A 1BB", "BT7 1NN", "D", "Dublin 6", "Dub", "D02 X28", "D02 X2855", ""]) {
      expect(looksLikeEircode(text), text).toBe(false);
    }
  });
});
