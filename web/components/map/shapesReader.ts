import type { AddProtocolAction } from "maplibre-gl";
import { FetchSource, PMTiles, Protocol } from "pmtiles";

import { untilItComes } from "@/lib/shapes";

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
  return (params, abort) => {
    const [, url] = /^pmtiles:\/\/(.+?\.pmtiles)/.exec(params.url)!;
    return untilItComes(async () => {
      if (!protocol.get(url)) protocol.add(new PMTiles(url));
      const reader = protocol.get(url);
      try {
        return await read(params, abort);
      } catch (e) {
        // Several tiles fail with one header: the first of them has replaced the reader
        if (!abort.signal.aborted && protocol.get(url) === reader) {
          const source = new FetchSource(url);
          source.mustReload = true;
          protocol.add(new PMTiles(source));
        }
        throw e;
      }
    }, abort.signal);
  };
}
