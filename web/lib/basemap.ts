/**
 * The map under the areas: OpenFreeMap's style, fetched apart from the map so that the areas
 * never wait for it (#366). MapLibre given the style's address does nothing until it has it.
 */
import type { StyleSpecification } from "maplibre-gl";

const HOST = "https://tiles.openfreemap.org";

/** Pauses between two tries, while its server does not answer (ms). */
const FIRST_PAUSE = 2_000;
const LONGEST_PAUSE = 30_000;

async function json<T>(url: string, init: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return (await res.json()) as T;
}

/** The style for a theme, once the server of its tiles has answered as well. The browser
 * keeps the style for a day, so it can be here with its server down and nothing to draw:
 * the tiles' description is asked for again each time ("no-cache"). */
async function fetchStyle(dark: boolean, signal: AbortSignal): Promise<StyleSpecification> {
  const style = await json<StyleSpecification>(`${HOST}/styles/${dark ? "dark" : "positron"}`, { signal });
  const tiles = Object.values(style.sources).flatMap((s) => ("url" in s && typeof s.url === "string" ? [s.url] : []));
  await Promise.all(tiles.map((url) => json(url, { signal, cache: "no-cache" })));
  return style;
}

/** Fetches the style until it has it: `found` once, `missing` after every try that failed.
 * Returns how to stop. */
export function followBasemap(dark: boolean, found: (style: StyleSpecification) => void, missing: () => void): () => void {
  const stop = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let pause = FIRST_PAUSE;
  const attempt = async () => {
    let style: StyleSpecification;
    try {
      style = await fetchStyle(dark, stop.signal);
    } catch {
      if (stop.signal.aborted) return;
      missing();
      timer = setTimeout(attempt, pause);
      pause = Math.min(pause * 2, LONGEST_PAUSE);
      return;
    }
    if (!stop.signal.aborted) found(style);
  };
  void attempt();
  return () => {
    stop.abort();
    clearTimeout(timer);
  };
}
