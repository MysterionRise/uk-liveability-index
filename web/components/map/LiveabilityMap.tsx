"use client";

/**
 * The choropleth: local authorities (zoomed out) → MSOAs → LSOAs (zoomed in), from
 * static PMTiles. Polygons carry only their code; colours come from feature-state, so
 * changing weights recolours instantly without new tiles. The assistant moves the map,
 * outlines areas and drops markers through the shared state.
 */
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useMemo, useRef, useState } from "react";

import { useData, useLiveability, useScores } from "@/components/AppData";
import { MapLegend } from "@/components/map/MapLegend";
import { usePanel } from "@/components/PanelContext";
import { LABEL_PREFIX, placeLabels, setLabelLanguage } from "@/components/map/placeLabels";
import { endRequests, shapesReader } from "@/components/map/shapesReader";
import { useTheme } from "@/components/ThemeProvider";
import { followBasemap } from "@/lib/basemap";
import { centreOf, findCentres } from "@/lib/centres";
import { fillColorExpression } from "@/lib/colors";
import { absoluteDataUrl } from "@/lib/config";
import { hoverWording, layerReading, legendBase, ownNations } from "@/lib/layerWording";
import { LAYERS, type MapLevel, flightPadding, levelAt } from "@/lib/mapLayers";
import { CHROME, FILL_OPACITY } from "@/lib/palette";
import { useLocale, useTranslations } from "next-intl";

import { useCoverageIn, useCoverageOf, useOfNeighbourhoods } from "@/lib/copy";
import { activeBbox, headlineWithin } from "@/lib/data";
import { useRankingOf } from "@/lib/rankings";
import { bboxOf } from "@/lib/state";

// Until the manifest arrives: the UK
const UK: [number, number, number, number] = [-8.7, 49.8, 1.8, 60.9];
// The lowest zoom the council tiles are cut at (pipeline serve/tiles.py)
const MIN_ZOOM = 4;

let protocolAdded = false;

// Where the last map was when it went, and the box it had flown to: a page of text takes the
// map away, and the next one starts from there (#371)
let left: { center: maplibregl.LngLat; zoom: number; bbox: unknown } | null = null;

// What the map opens with: nothing under the areas until the basemap is here
const NO_BASEMAP: maplibregl.StyleSpecification = { version: 8, sources: {}, layers: [] };

// Where the dots of the areas are that are too small to have a shape at this zoom
const DOTS = "dots";
// How wide the line around a highlighted area is, px
const OUTLINE = 2.5;
const OVERLAY_SOURCES = new Set<string>([...LAYERS.map((l) => l.id), "pois", DOTS]);

function ours(layerId: string): boolean {
  return layerId === "pois" || layerId.startsWith(LABEL_PREFIX) || LAYERS.some((l) => layerId.startsWith(`${l.id}-`));
}

/** Where fills and borders go: above the basemap's roads and boundaries, under its labels. */
function fillSlot(layers: { id: string; type: string }[]): number {
  // The first label after the last non-symbol layer. (The dark style has a water label
  // before its roads, so "the first symbol layer" would put the fills under the roads.)
  return layers.findLastIndex((l) => l.type !== "symbol") + 1;
}

/** Keeps our sources and layers through a basemap swap, so the choropleth never blanks. */
function carryOverlay(
  previous: maplibregl.StyleSpecification | undefined,
  next: maplibregl.StyleSpecification,
): maplibregl.StyleSpecification {
  if (!previous) return next;
  const sources = { ...next.sources };
  for (const [id, source] of Object.entries(previous.sources)) if (OVERLAY_SOURCES.has(id)) sources[id] = source;
  const carried = previous.layers.filter((l) => ours(l.id));
  const under = carried.filter((l) => l.type === "fill" || (l.type === "line" && !l.id.endsWith("-highlight")));
  const over = carried.filter((l) => !under.includes(l));
  const slot = fillSlot(next.layers);
  return { ...next, sources, layers: [...next.layers.slice(0, slot), ...under, ...next.layers.slice(slot), ...over] };
}

// The boundaries' own notices until the manifest says which sources drew them
const FALLBACK_CREDITS = [
  "Contains OS data © Crown copyright and database right; ONS; NRS; Contains Ordnance Survey of Northern Ireland information licensed under the OGL v3.0; NISRA",
];

/** What the map must credit for its boundaries: the attribution of every boundary source in
 * the manifest (so a nation's notice cannot be missed when it joins, #186). */
export function boundaryCredits(manifest: { sources?: Record<string, { attribution?: string }> } | null | undefined): string[] {
  const sources = manifest?.sources ?? {};
  const credits = Object.entries(sources)
    .filter(([slug]) => /boundar|admin_areas|centroid/.test(slug))
    .map(([, s]) => s.attribution?.trim())
    .filter((a): a is string => !!a);
  const unique = [...new Set(credits)];
  return unique.length ? unique : FALLBACK_CREDITS;
}

/** The compact attribution opens expanded on load and would sit under the legend on a
 * phone until the first drag; start it collapsed, the licence a tap away (#114). */
function collapseAttribution(container: HTMLElement | null): void {
  const attrib = container?.querySelector(".maplibregl-ctrl-attrib");
  if (attrib?.classList.contains("maplibregl-compact-show")) {
    attrib.classList.remove("maplibregl-compact-show");
    attrib.querySelector("button")?.setAttribute("aria-expanded", "false");
  }
}

/** Does the work when the map comes to rest, and again as the shapes it shows arrive after
 * that. "idle" alone waits for every request, and one that is refused can wait for long (#367). */
function whenDrawn(map: maplibregl.Map, work: () => void): () => void {
  let later: ReturnType<typeof setTimeout>;
  const onTile = (e: maplibregl.MapSourceDataEvent) => {
    if (!e.tile || !LAYERS.some(({ id }) => id === e.sourceId)) return;
    clearTimeout(later);
    // Several come at once, and they are drawn before they can be looked at
    later = setTimeout(work, 100);
  };
  map.on("moveend", work);
  map.on("idle", work);
  map.on("sourcedata", onTile);
  return () => {
    clearTimeout(later);
    map.off("moveend", work);
    map.off("idle", work);
    map.off("sourcedata", onTile);
  };
}

/** Adds our sources and layers once per style, and (re)applies the theme's colours. */
function addOverlay(map: maplibregl.Map, dark: boolean): void {
  const chrome = CHROME[dark ? "dark" : "light"];
  if (!map.getSource("lsoa")) addOverlayLayers(map, chrome);
  for (const layer of LAYERS) {
    map.setPaintProperty(`${layer.id}-fill`, "fill-color", fillColorExpression(dark) as never);
    map.setPaintProperty(`${layer.id}-line`, "line-color", chrome.surface);
    map.setPaintProperty(`${layer.id}-highlight`, "line-color", chrome.accent);
    map.setPaintProperty(`${layer.id}-dot`, "circle-color", chrome.accent);
    map.setPaintProperty(`${layer.id}-dot`, "circle-stroke-color", chrome.surface);
  }
  map.setPaintProperty("pois", "circle-color", chrome.accent);
  map.setPaintProperty("pois", "circle-stroke-color", chrome.surface);
}

function addOverlayLayers(map: maplibregl.Map, chrome: (typeof CHROME)["light"]): void {
  for (const layer of LAYERS) {
    map.addSource(layer.id, {
      type: "vector",
      url: `pmtiles://${absoluteDataUrl()}/tiles/${layer.id}.pmtiles`,
      promoteId: { [layer.id]: layer.key },
    });
    map.addLayer({
      id: `${layer.id}-fill`,
      type: "fill",
      source: layer.id,
      "source-layer": layer.id,
      minzoom: layer.minzoom,
      maxzoom: layer.maxzoom,
      paint: { "fill-opacity": FILL_OPACITY[layer.id] },
    });
    map.addLayer({
      id: `${layer.id}-line`,
      type: "line",
      source: layer.id,
      "source-layer": layer.id,
      minzoom: layer.minzoom,
      maxzoom: layer.maxzoom,
      paint: { "line-color": chrome.surface, "line-width": 0.3, "line-opacity": 0.6 },
    });
  }
  map.addSource(DOTS, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  // Over every tier's fill, whether or not a basemap comes between them (carryOverlay)
  for (const layer of LAYERS) {
    // Outlines are there from the first zoom that has the shapes, which a ranking's flight
    // can land on before they are coloured (#362), and stay when zoomed past the layer's own
    // band (an MSOA picked from a ranking is still outlined once its LSOAs are showing).
    // Hidden while there is nothing to outline, or its tiles would load for nothing
    map.addLayer({
      id: `${layer.id}-highlight`,
      type: "line",
      source: layer.id,
      "source-layer": layer.id,
      minzoom: layer.tiles,
      filter: ["in", ["get", layer.key], ["literal", []]],
      layout: { visibility: "none" },
      paint: { "line-color": chrome.accent, "line-width": OUTLINE },
    });
    // Below that zoom a dot stands for the shape
    map.addLayer({
      id: `${layer.id}-dot`,
      type: "circle",
      source: DOTS,
      maxzoom: layer.tiles,
      filter: ["==", ["get", "tier"], layer.id],
      paint: { "circle-radius": 4, "circle-color": chrome.accent, "circle-stroke-width": 1.5, "circle-stroke-color": chrome.surface },
    });
  }
  map.addSource("pois", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({
    id: "pois",
    type: "circle",
    source: "pois",
    paint: {
      "circle-radius": 6,
      "circle-color": chrome.accent,
      "circle-stroke-width": 2,
      "circle-stroke-color": chrome.surface,
    },
  });
}

type Nation = "E" | "W" | "S" | "N" | "I";

/** The area under the mouse, and where the mouse is on the map. */
interface Pointed {
  x: number;
  y: number;
  level: MapLevel;
  code: string;
  name: string;
}

// How long after a touch a mousemove is the browser's own, made for the tap (ms)
const AFTER_TOUCH = 1000;

export function LiveabilityMap() {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  // Bumped whenever our sources are new to the map: they come without feature-state, so
  // the colouring effect must re-run even if "ready" flips false→true within one render
  const [styleVersion, setStyleVersion] = useState(0);
  const ready = styleVersion > 0;
  // What the mouse is over, not what is said of it: the sentence is worded as the page
  // draws, from the values, the base and the language of the moment (#360)
  const [pointed, setPointed] = useState<Pointed | null>(null);
  // The tier of areas in view, which the legend names
  const [level, setLevel] = useState<MapLevel>("lad");
  // Northern Ireland's neighbourhoods are its small areas, with figures of their own, and at
  // the neighbourhoods' zoom the legend called them averages (#358). Which of those in view
  // have their own: none, all of them, or those of one nation
  const [own, setOwn] = useState<"none" | "all" | Nation>("none");
  const dark = useTheme().mode === "dark";
  const locale = useLocale();
  const { manifest, scores } = useData();
  const { state, update } = useLiveability();
  // Parents coloured by the last recolour, per source, so a parent without a value on
  // the next layer is cleared
  const paintedRef = useRef<{ msoa: Set<string>; lad: Set<string> }>({ msoa: new Set(), lad: new Set() });
  const tn = useTranslations("Nations");
  const td = useTranslations("Demo");
  const { setTab, part } = usePanel();
  const setTabRef = useRef(setTab);
  useEffect(() => {
    setTabRef.current = setTab;
  }, [setTab]);
  const t = useTranslations("Map");
  const tLegend = useTranslations("Legend");
  const values = useScores(state);
  // A layer only some nations have (domestic rates, schools) is compared among the areas of
  // those nations, and the legend and hover say so (#136, #357)
  const layerNations = values?.nations ?? null;
  const coverageIn = useCoverageIn(layerNations ?? undefined);
  // Nations whose headline compares within themselves get a second line (#147)
  const apart = ownNations(manifest, layerNations);
  // The demo ranks its areas among themselves, not among every area of the countries
  // it is cut from, and its legend says so (#239)
  const everyArea = manifest?.demo
    ? layerNations
      ? tLegend("againstDemoIn", { coverageIn })
      : tLegend("againstDemo")
    : tLegend("against.uk", { coverageIn });
  const reading = useMemo(() => layerReading(manifest, state.map.layer), [manifest, state.map.layer]);
  const base = legendBase(reading, state.compare_within);
  const against =
    base === "eachNation"
      ? tLegend(manifest?.demo ? "eachNationDemo" : "eachNation")
      : base !== "uk"
        ? tLegend(`against.${base}`, { coverageIn })
        : apart.length
          ? `${everyArea} · ${tLegend("ownNation", {
              nations: apart.map((c) => tn(c as Nation)).join(", "),
              in: apart.map((c) => tn(`in_${c}` as "in_E" | "in_W" | "in_S" | "in_N" | "in_I")).join(", "),
            })}`
          : everyArea;
  // "of the UK and Ireland": what the headline percentile compares against
  const coverageOf = useCoverageOf();
  const ofNeighbourhoods = useOfNeighbourhoods();

  /** What the hover says of an area, on the layer and the base of the legend. */
  const hoverText = ({ level, code, name }: Pointed): string | null => {
    if (!values || !scores) return null;
    const { measure } = values;
    const v = level === "lsoa" ? values.lsoa[scores.index.get(code) ?? -1] : values[level].get(code);
    if (v === undefined || Number.isNaN(v)) {
      return measure ? t("hoverNoData", { name, layer: measure }) : t("hoverNoScore", { name });
    }
    // The value is already within the nation or the urban/rural class when that is chosen
    // (#113), and always within the nation for a measure that is ranked there (#335). An
    // area's code starts with its nation's letter
    const nation = code[0] as Nation;
    // Northern Ireland's neighbourhoods are its small areas: each has the place of one
    const of = level === "lad" ? "council" : level === "msoa" && !scores.index.has(code) ? "neighbourhood" : "small area";
    const nationIn = tn(`in_${nation}`);
    const place = values.standing?.(code) ?? { behind: v, level: 0 };
    const { key, pct, level: equal, ownNation } = hoverWording(reading, place, state.compare_within, {
      // Nations whose headline compares within themselves (#147): "of Ireland"
      ownHeadline: headlineWithin(manifest)[nation] === "nation",
      limited: layerNations !== null,
      of,
    });
    const text = t(key, {
      name: [name, measure].filter(Boolean).join(" · "),
      pct,
      coverageIn,
      of:
        of === "neighbourhood"
          ? ofNeighbourhoods(ownNation ? nationIn : layerNations ? coverageIn : undefined)
          : !ownNation
            ? coverageOf
            : manifest?.demo
              ? td("ofAreasIn", { coverageIn: nationIn })
              : tn(`of_${nation}`),
    });
    return equal ? t("levelWith", { text, pct: equal }) : text;
  };
  const hover = pointed && hoverText(pointed);
  const tier =
    level !== "msoa" || own === "none"
      ? tLegend(`level.${level}`)
      : own === "all"
        ? tLegend("level.msoaOwn")
        : tLegend("level.msoaMixed", { coverageIn: tn(`in_${own}`) });
  const appliedBbox = useRef<unknown>(null);
  // The basemap's server did not answer: the legend says so, and it is asked again
  const [basemapMissing, setBasemapMissing] = useState(false);

  const darkRef = useRef(dark);
  // The attribution control, rebuilt when the manifest's boundary credits arrive (#186)
  const attribRef = useRef<maplibregl.AttributionControl | null>(null);
  useEffect(() => {
    darkRef.current = dark;
  }, [dark]);
  const localeRef = useRef(locale);
  const manifestRef = useRef(manifest);
  const boxRef = useRef(state.map.bbox);
  useEffect(() => {
    boxRef.current = state.map.bbox;
  }, [state.map.bbox]);
  // The build's nations decide the opening view; fit once the manifest is in, unless a
  // shared link or the assistant already set a view
  useEffect(() => {
    manifestRef.current = manifest;
    const map = mapRef.current;
    if (map && manifest && !state.map.bbox && !appliedBbox.current) {
      map.fitBounds(activeBbox(manifest), { animate: false });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [manifest]);

  // Create the map with our sources and layers; the basemap comes under them when it is
  // here, and a style that had to be rebuilt for it is given them again
  useEffect(() => {
    if (!container.current) return;
    if (!protocolAdded) {
      maplibregl.addProtocol("pmtiles", shapesReader());
      // Copied from node_modules by scripts/copy-maplibre-worker.mjs
      maplibregl.setWorkerUrl("/maplibre-gl-worker.mjs");
      protocolAdded = true;
    }
    // Unless the assistant or a link has asked for another place in the meantime
    const back = left && left.bbox === (boxRef.current ?? null) ? left : null;
    appliedBbox.current = back?.bbox ?? null;
    const map = new maplibregl.Map({
      container: container.current,
      style: NO_BASEMAP,
      ...(back
        ? { center: back.center, zoom: back.zoom }
        : { bounds: manifestRef.current ? activeBbox(manifestRef.current) : UK }),
      // The council tiles start at zoom 4: below it the map is a blank basemap, which is
      // where fitting the whole build into a phone's map landed
      minZoom: MIN_ZOOM,
      attributionControl: false, // added below, with the manifest's boundary credits
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    // MapLibre logs every failed tile request, including the range requests the browser
    // cancels when the view moves on; those are not errors (#118)
    map.on("error", (e) => {
      const err = (e as unknown as { error?: { name?: string; message?: string } }).error;
      if (err && (err.name === "AbortError" || /abort|cancel|Failed to fetch/i.test(err.message ?? ""))) return;
      console.error(err ?? e);
    });
    // MapLibre opens the attribution on first paint: closed again until the visitor presses
    // its button. Not until "load", which a refused request for shapes keeps away (#367)
    const frame = container.current;
    const attribWatch = new MutationObserver(() => collapseAttribution(frame));
    attribWatch.observe(frame, { subtree: true, attributes: true, attributeFilter: ["class"] });
    collapseAttribution(frame);
    const onPress = (e: MouseEvent) => {
      if ((e.target as Element).closest(".maplibregl-ctrl-attrib-button")) attribWatch.disconnect();
    };
    frame.addEventListener("click", onPress, { capture: true });
    let coloured: maplibregl.Source | undefined;
    map.on("style.load", () => {
      addOverlay(map, darkRef.current);
      placeLabels(map, darkRef.current ? "dark" : "light", localeRef.current);
      // The areas' colours are kept by their source. MapLibre puts a basemap under the same
      // sources when it can; when it has to build the style again they are new ones, bare
      const source = map.getSource("lsoa");
      if (source === coloured) return;
      coloured = source;
      setStyleVersion((v) => v + 1);
    });
    const onZoom = () => setLevel(levelAt(map.getZoom()));
    onZoom();
    map.on("zoom", onZoom);
    mapRef.current = map;
    // Exposed for end-to-end tests and debugging (not in production builds unless asked)
    if (process.env.NODE_ENV !== "production" || process.env.NEXT_PUBLIC_EXPOSE_MAP === "1") {
      (window as unknown as { __map: unknown }).__map = map;
    }
    return () => {
      setStyleVersion(0);
      // Or it would go on closing the credits of the next map: this one never loads
      attribWatch.disconnect();
      frame.removeEventListener("click", onPress, { capture: true });
      // On its way it is nowhere yet
      left = map.isMoving() ? null : { center: map.getCenter(), zoom: map.getZoom(), bbox: appliedBbox.current };
      map.remove();
      endRequests();
      mapRef.current = null;
      attribRef.current = null;
      // The view applied went with this map: a new one (StrictMode's remount in
      // development) must fly to the same area again. A shared link whose area was found
      // before the map's chunk loaded otherwise left the new map on the opening view
      appliedBbox.current = null;
    };
  }, []);

  // The attribution control carries the boundaries' notices from the manifest (#186); it is
  // rebuilt when they arrive, and starts collapsed as the first one does
  const credits = useMemo(() => boundaryCredits(manifest), [manifest]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    // A control of a map that has since been removed (React re-running effects in
    // development) must not be removed again: MapLibre would call off() on no map
    const previous = attribRef.current as (maplibregl.AttributionControl & { _map?: unknown }) | null;
    if (previous && previous._map === map) map.removeControl(previous);
    const control = new maplibregl.AttributionControl({ compact: true, customAttribution: credits });
    map.addControl(control, "bottom-right");
    attribRef.current = control;
    collapseAttribution(container.current);
  }, [credits, ready]);

  // The basemap of the theme, laid under the areas. Their own colours change with the theme
  // at once, as the legend's do, whether or not a basemap comes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    addOverlay(map, dark);
    return followBasemap(
      dark,
      (style) => {
        setBasemapMissing(false);
        map.setStyle(style, { transformStyle: carryOverlay });
      },
      () => setBasemapMissing(true),
    );
  }, [dark, ready]);

  // Place names follow the interface language
  useEffect(() => {
    localeRef.current = locale;
    const map = mapRef.current;
    if (map && ready) setLabelLanguage(map, locale);
  }, [locale, ready]);

  // Colour every area for the current weights and layer
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !values || !scores || !map.getSource("lsoa")) return;
    performance.mark("lix-recolour-start");
    for (let i = 0; i < scores.n; i++) {
      const v = values.lsoa[i];
      map.setFeatureState(
        { source: "lsoa", sourceLayer: "lsoa", id: scores.codes[i] },
        { v: Number.isNaN(v) ? null : v },
      );
    }
    // A council or neighbourhood with no value on this layer (every Northern Irish
    // one on the education layer) is cleared, or it keeps the last layer's colour
    for (const [source, next] of [["msoa", values.msoa], ["lad", values.lad]] as const) {
      const painted = paintedRef.current[source];
      for (const code of painted) {
        if (!next.has(code)) map.setFeatureState({ source, sourceLayer: source, id: code }, { v: null });
      }
      for (const [code, v] of next) map.setFeatureState({ source, sourceLayer: source, id: code }, { v });
      paintedRef.current[source] = new Set(next.keys());
    }
    performance.measure("lix-recolour", "lix-recolour-start");
  }, [ready, styleVersion, values, scores]);

  // Highlighted and selected areas, by tier (a Northern Irish area is in two), and in a council
  // that is open, the small area that its card shows
  const shown = part && part.of === state.map.selected ? part.code : null;
  const outlined = useMemo((): Record<MapLevel, string[]> => {
    if (!scores) return { lad: [], msoa: [], lsoa: [] };
    const codes = [...state.map.highlighted, state.map.selected, shown].filter((c) => c !== null);
    const [lads, msoas] = [new Set(scores.lad), new Set(scores.msoa)];
    return {
      lad: codes.filter((c) => lads.has(c)),
      msoa: codes.filter((c) => msoas.has(c)),
      lsoa: codes.filter((c) => scores.index.has(c)),
    };
  }, [scores, state.map.highlighted, state.map.selected, shown]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    for (const layer of LAYERS) {
      const codes = outlined[layer.id];
      map.setFilter(`${layer.id}-highlight`, ["in", ["get", layer.key], ["literal", codes]]);
      map.setLayoutProperty(`${layer.id}-highlight`, "visibility", codes.length ? "visible" : "none");
    }
    // The heavier line goes all the way round: with one weight the part's border only cut the
    // council in two, and did not say on which side the part is
    // (With no part to tell apart, one width for all: a rule by area lays the tiles out again.)
    map.setPaintProperty("lsoa-highlight", "line-width", shown ? ["match", ["get", "lsoa21cd"], shown, 5, OUTLINE] : OUTLINE);
  }, [ready, styleVersion, outlined, shown]);

  // The numbers of a ranking's rows on the outlines of its areas, the first on top where they
  // meet. Not a layer of the map: a layer's text needs the basemap's letters, and the areas are
  // there without a basemap
  const ranking = useRankingOf(state.map.highlighted);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !ranking) return;
    const markers = ranking.toReversed().map(({ rank, centre }) => {
      const element = document.createElement("div");
      element.className = "map-number";
      element.dataset.testid = "map-number";
      // The list says it in words
      element.ariaHidden = "true";
      element.textContent = String(rank);
      return new maplibregl.Marker({ element }).setLngLat([centre.lon, centre.lat]).addTo(map);
    });
    return () => markers.forEach((marker) => marker.remove());
  }, [ready, ranking]);

  // Markers for places the assistant found
  useEffect(() => {
    const map = mapRef.current;
    const source = map?.getSource("pois") as maplibregl.GeoJSONSource | undefined;
    if (!map || !ready || !source) return;
    source.setData({
      type: "FeatureCollection",
      features: state.map.pois.map((p) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: [p.point.lon, p.point.lat] },
        properties: { name: p.name ?? p.category, category: p.category },
      })),
    });
  }, [ready, styleVersion, state.map.pois]);

  // Fly to the area the assistant (or a list click) asked for. By the box itself, not its
  // corners: the same place asked for again is a new box, and the map may have been moved
  // away from it since (#285); an answer that sets no box keeps the page's (withPageBox)
  useEffect(() => {
    const map = mapRef.current;
    const bbox = bboxOf(state.map.bbox);
    if (!map || !bbox || state.map.bbox === appliedBbox.current) return;
    appliedBbox.current = state.map.bbox;
    map.fitBounds(
      [
        [bbox[0], bbox[1]],
        [bbox[2], bbox[3]],
      ],
      { padding: flightPadding(map.getContainer().clientWidth, map.getContainer().clientHeight), maxZoom: 14, duration: 800 },
    );
  }, [state.map.bbox]);

  // The dots, where the map comes to rest zoomed out past the shapes. After the flight
  // above on purpose: on its way there the map is moving, and most flights land where the
  // shapes are and need no centres looked up
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    let live = true;
    const draw = () => {
      const features = LAYERS.flatMap(({ id }) =>
        outlined[id].flatMap((code) => {
          const centre = centreOf(code);
          return centre
            ? [{ type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [centre.lon, centre.lat] }, properties: { code, tier: id } }]
            : [];
        }),
      );
      (map.getSource(DOTS) as maplibregl.GeoJSONSource).setData({ type: "FeatureCollection", features });
    };
    const mark = async () => {
      if (map.isMoving()) return;
      const bare = LAYERS.filter((l) => map.getZoom() < l.tiles).flatMap((l) => outlined[l.id]);
      if (!bare.some((code) => !centreOf(code))) return;
      await findCentres(bare);
      if (live) draw();
    };
    draw();
    void mark();
    map.on("moveend", mark);
    return () => {
      live = false;
      map.off("moveend", mark);
    };
  }, [ready, styleVersion, outlined]);

  // Looked up when the map is at rest: it takes the map some 20 ms
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !scores || !values) return;
    const look = () => {
      if (map.isMoving() || levelAt(map.getZoom()) !== "msoa") return;
      // Those in grey have no figure of either kind: no data on the layer, or an area at the
      // edge of the demo, which has shapes for more areas than it has scores
      const codes = map
        .queryRenderedFeatures({ layers: ["msoa-fill"] })
        .map((f) => String(f.id))
        .filter((code) => values.msoa.has(code));
      const theirs = codes.filter((code) => scores.index.has(code));
      setOwn(!theirs.length ? "none" : theirs.length === codes.length ? "all" : (theirs[0][0] as Nation));
    };
    look();
    return whenDrawn(map, look);
  }, [ready, styleVersion, scores, values]);

  // Click to select; hover to see which area it is, and its value
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    // Of the tier that is coloured: an outline loads the tiles of its own tier from a lower
    // zoom, and MapLibre finds the areas in them that it does not draw yet (#564)
    const areaAt = (point: maplibregl.Point) =>
      map.queryRenderedFeatures(point, { layers: [`${levelAt(map.getZoom())}-fill`] })[0];
    const onClick = (e: maplibregl.MapMouseEvent) => {
      const f = areaAt(e.point);
      if (!f) return;
      if (f.layer.id === "lsoa-fill") {
        const code = String(f.properties.lsoa21cd);
        update((s) => ({ ...s, map: { ...s.map, selected: code } }));
        // The profile lives under the Area tab: a click shows it, whatever tab was open
        setTabRef.current("area");
      } else {
        map.easeTo({ center: e.lngLat, zoom: f.layer.id === "lad-fill" ? 8 : 10.5 });
      }
    };
    // Where the mouse is on the map, kept while the map moves under it
    let mouse: maplibregl.Point | null = null;
    let touched = -Infinity;
    const look = () => {
      const f = mouse && !map.isMoving() ? areaAt(mouse) : undefined;
      map.getCanvas().style.cursor = f ? "pointer" : "";
      if (!mouse || !f) return setPointed(null);
      const next: Pointed = {
        x: mouse.x,
        y: mouse.y,
        level: f.source as MapLevel,
        // The feature's id is the area's code (promoteId)
        code: String(f.id),
        name: String(f.properties.name ?? f.id),
      };
      setPointed((was) => (was && was.x === next.x && was.y === next.y && was.code === next.code && was.level === next.level ? was : next));
    };
    const onMouseMove = (e: maplibregl.MapMouseEvent) => {
      // A tap is followed by a mousemove of the browser's making, and by no mouseout: the
      // text would stay on the map with no mouse there to take it away
      if (e.originalEvent.timeStamp - touched < AFTER_TOUCH) return;
      mouse = e.point;
      look();
    };
    const onLeave = () => {
      mouse = null;
      look();
    };
    const onTouch = (e: maplibregl.MapTouchEvent) => {
      touched = e.originalEvent.timeStamp;
      onLeave();
    };
    // Gone while the map moves, and back for what is under the mouse once it has stopped
    map.on("movestart", look);
    const forget = whenDrawn(map, look);
    const touches = ["touchstart", "touchend", "touchcancel"] as const;
    map.on("click", onClick);
    map.on("mousemove", onMouseMove);
    map.on("mouseout", onLeave);
    for (const type of touches) map.on(type, onTouch);
    return () => {
      map.off("click", onClick);
      map.off("mousemove", onMouseMove);
      map.off("mouseout", onLeave);
      map.off("movestart", look);
      forget();
      for (const type of touches) map.off(type, onTouch);
    };
  }, [ready, update]);

  return (
    <div className="map-frame relative h-full w-full" data-testid="map">
      <div ref={container} className="h-full w-full" />
      {pointed && hover && (
        <div
          data-testid="map-hover"
          className="pointer-events-none absolute z-10 rounded-md border border-[var(--border)] bg-[var(--surface-1)] px-2 py-1 text-xs text-[var(--text-primary)] shadow"
          style={{ left: pointed.x + 12, top: pointed.y + 12 }}
        >
          {hover}
        </div>
      )}
      {values && <MapLegend label={values.notice ?? values.label} against={against} tier={tier} reading={reading} dark={dark} basemapMissing={basemapMissing} />}
    </div>
  );
}
