/** The map's tiers of area, from zoomed out to zoomed in, and the zooms each is coloured at. */
export const LAYERS = [
  { id: "lad", key: "lad_cd", minzoom: 0, maxzoom: 7 },
  { id: "msoa", key: "msoa21cd", minzoom: 7, maxzoom: 9.5 },
  { id: "lsoa", key: "lsoa21cd", minzoom: 9.5, maxzoom: 24 },
] as const;

export type MapLevel = (typeof LAYERS)[number]["id"];

/** The tier drawn at a zoom. */
export function levelAt(zoom: number): MapLevel {
  return (LAYERS.findLast((l) => zoom >= l.minzoom) ?? LAYERS[0]).id;
}
