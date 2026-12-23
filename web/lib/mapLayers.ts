/** The map's tiers of area, from zoomed out to zoomed in: the zooms each is coloured at, and
 * the first zoom its tiles are cut at (pipeline serve/tiles.py), below which it has no shape. */
export const LAYERS = [
  { id: "lad", key: "lad_cd", minzoom: 0, maxzoom: 7, tiles: 4 },
  { id: "msoa", key: "msoa21cd", minzoom: 7, maxzoom: 9.5, tiles: 6 },
  { id: "lsoa", key: "lsoa21cd", minzoom: 9.5, maxzoom: 24, tiles: 8 },
] as const;

export type MapLevel = (typeof LAYERS)[number]["id"];

/** The tier drawn at a zoom. */
export function levelAt(zoom: number): MapLevel {
  return (LAYERS.findLast((l) => zoom >= l.minzoom) ?? LAYERS[0]).id;
}

/** The pixels left free around what a flight goes to: 60, on a small map an eighth of its
 * shorter side. MapLibre does not fly at all where the padding leaves nothing (#362). */
export function flightPadding(width: number, height: number): number {
  return Math.min(60, Math.floor(Math.min(width, height) / 8));
}
