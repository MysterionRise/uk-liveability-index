import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** A fresh copy of the module, which keeps what it has looked up, before an API that answers
 * by `reply`. */
async function centres(reply: (code: string) => Response | Promise<Response>) {
  vi.resetModules();
  const fetch = vi.fn(async (url: string) => reply(new URL(url, "http://x").searchParams.get("q")!));
  vi.stubGlobal("fetch", fetch);
  return { ...(await import("./centres")), requests: () => fetch.mock.calls.length };
}
const found = (code: string) => new Response(JSON.stringify([{ code, name: code, centre: { lon: -1.5, lat: 53.8 } }]));
const refused = () => new Response("", { status: 502 });
const CODES = Array.from({ length: 20 }, (_, i) => `E010113${10 + i}`);

describe("the centres of a ranking's areas", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("are asked for once, a code that the search does not know included", async () => {
    const { findCentres, centreOf, requests } = await centres((code) => (code === CODES[3] ? new Response("[]") : found(code)));
    for (let i = 0; i < 6; i++) await findCentres(CODES);
    expect(requests()).toBe(20);
    expect(centreOf(CODES[0])).toEqual({ lon: -1.5, lat: 53.8 });
    expect(centreOf(CODES[3])).toBeUndefined();
  });

  it("are not asked for again while the first answers are on their way", async () => {
    let open = () => {};
    const gate = new Promise<void>((go) => (open = go));
    const { findCentres, centreOf, requests } = await centres(async (code) => {
      await gate;
      return found(code);
    });
    const looks = [findCentres(CODES), findCentres(CODES), findCentres(CODES)];
    open();
    await Promise.all(looks);
    expect(requests()).toBe(20);
    expect(CODES.every(centreOf)).toBe(true);
  });

  it("are left for a while after a refusal, however often the map comes to rest (#362)", async () => {
    let up = false;
    const { findCentres, centreOf, requests } = await centres((code) => (up ? found(code) : refused()));
    for (let i = 0; i < 6; i++) {
      await findCentres(CODES);
      vi.advanceTimersByTime(1_000);
    }
    expect(requests()).toBe(20);
    up = true;
    vi.advanceTimersByTime(15_000);
    await findCentres(CODES);
    expect(requests()).toBe(40);
    expect(CODES.every(centreOf)).toBe(true);
  });
});
