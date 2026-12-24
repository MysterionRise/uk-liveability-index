import type { AddProtocolAction } from "maplibre-gl";
import { FetchSource, PMTiles, Protocol } from "pmtiles";

import { untilItComes } from "@/lib/shapes";

// The requests under way
const asking = new Set<AbortController>();

/** Ends the requests of a map that is taken away. MapLibre ends those for a source, but a tile
 * is asked for by its worker, which is not listened to once the map is gone. */
export function endRequests() {
  for (const request of asking) request.abort();
}

/**
 * How MapLibre gets the shapes: byte ranges of one file per tier. The library that reads them
 * keeps what it was told of a file's header and index, a refusal too: one 502 there left the
 * map without areas for the rest of the visit (#367). So a request that fails is made again
 * with a reader that has kept nothing. That one doesn't take the browser's copies either,
 * since a damaged one would come back.
 */
export function shapesReader(): AddProtocolAction {
  const protocol = new Protocol();
  const read: AddProtocolAction = protocol.tile;
  return async (params, { signal }) => {
    const [, url] = /^pmtiles:\/\/(.+?\.pmtiles)/.exec(params.url)!;
    const request = new AbortController();
    signal.addEventListener("abort", () => request.abort(), { once: true });
    asking.add(request);
    const ask = async () => {
      if (!protocol.get(url)) protocol.add(new PMTiles(url));
      const reader = protocol.get(url);
      try {
        return await read(params, request);
      } catch (e) {
        // Several tiles fail with one header: the first of them has replaced the reader
        if (!request.signal.aborted && protocol.get(url) === reader) {
          const source = new FetchSource(url);
          source.mustReload = true;
          protocol.add(new PMTiles(source));
        }
        throw e;
      }
    };
    try {
      return await untilItComes(ask, request.signal);
    } finally {
      asking.delete(request);
    }
  };
}
