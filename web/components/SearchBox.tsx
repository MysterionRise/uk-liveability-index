"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { useData, useLiveability } from "@/components/AppData";
import { usePanel } from "@/components/PanelContext";
import { ShortlistFull } from "@/components/SavedAreas";
import { AreaActions, AreaActionsRoom } from "@/components/genui/AreaActions";
import { searchPlaces } from "@/lib/api";
import type { FoundPlace } from "@/lib/contracts.gen";
import { withCouncil } from "@/lib/cards";
import { useCoverageIn, useDemoCityList } from "@/lib/copy";
import { looksLikeEircode } from "@/lib/eircode";
import { capitalise, nationOf, useLevelWords } from "@/lib/levels";
import { dropNumbers } from "@/lib/rankings";

// Kinds with a word of their own; an area tier takes its nation's word (lib/levels)
const KINDS = ["postcode", "postcode_district", "postcode_sector", "place", "county", "region", "nation"] as const;
const TIERS = ["lsoa", "msoa", "lad"];
// The gazetteer's settlement types → the words the catalogue has for them
const TYPE_KEYS: Record<string, "city" | "town" | "village" | "hamlet" | "suburb" | "other"> = {
  City: "city",
  Town: "town",
  Village: "village",
  Hamlet: "hamlet",
  "Suburban Area": "suburb",
  "Other Settlement": "other",
};

// As a rule not much larger than one small area, but the gazetteer gives no size, and Purley
// is an "Other Settlement" of a whole neighbourhood: what the card says of them has to be
// true of any size (the point that the gazetteer gives is in the area)
const SMALL_PLACES = ["Village", "Hamlet", "Other Settlement"];
// The longest search the API reads (main.py's /search)
const MAX_QUERY = 200;
// Between the list and the window's edge, px
const MARGIN = 16;

/** What a result opens the card of: its small area, or a neighbourhood itself (#405). */
const cardOf = (place: FoundPlace): string | null => place.lsoa21cd ?? (place.kind === "msoa" ? (place.code ?? null) : null);

/** Postcode or place search: opens an area's profile without going through the chat. */
export function SearchBox() {
  const t = useTranslations("Search");
  const locale = useLocale();
  const coverageIn = useCoverageIn();
  // The demo holds six cities: a place it lacks is not missing from the UK and Ireland,
  // and the README's own example (Hebden Bridge) is one (#239)
  const demoCities = useDemoCityList();
  const level = useLevelWords();
  const { update } = useLiveability();
  const { manifest } = useData();
  const { setTab, setSearched } = usePanel();
  const [query, setQuery] = useState("");
  // Results remember the query they answer, so Enter never picks a stale one
  const [found, setFound] = useState<{ query: string; places: FoundPlace[] }>({
    query: "",
    places: [],
  });
  const results = found.query === query.trim() ? found.places : [];
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  // The query whose search failed, and how often the box was returned to since
  const [failed, setFailed] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef("");
  const boxRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  // Only typing asks for the list. The box also searches again when a choice puts the
  // place's name in it and when the page's language changes, and the list came back over
  // the map with nothing to close it (#364)
  const typed = useRef(false);

  useEffect(() => {
    const q = query.trim();
    latest.current = q; // of an emptied box too: the answer to what stood in it opened the list
    if (q.length < 2) return;
    // Only what was typed is answered with a list, whatever the answer
    const show = () => typed.current && document.activeElement === inputRef.current && setOpen(true);
    const timer = setTimeout(() => {
      searchPlaces(q, locale)
        .then((places) => {
          if (latest.current !== q) return; // a newer query is on its way
          setFound({ query: q, places });
          setActive(0);
          setFailed(null);
          show();
        })
        .catch(() => {
          if (latest.current !== q) return;
          setFailed(q);
          show();
        });
    }, 200);
    return () => clearTimeout(timer);
  }, [query, locale, attempt]);

  // The list is wider than the box. It starts at the box's left edge, or as far to the left
  // of it as the window's right edge asks: hung from the box's right edge, it began off the
  // screen where the header has just fitted into one row (762 to 825 px, #364)
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const [box, list] = [boxRef.current, listRef.current];
      if (!box || !list) return;
      const room = document.documentElement.clientWidth - MARGIN - list.offsetWidth;
      list.style.left = `${Math.min(0, room - box.getBoundingClientRect().left)}px`;
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [open]);

  // A press on what cannot take the focus leaves it in the box on a touch screen, and a list
  // that says there are no matches has no choice to escape from: the page closes it
  useEffect(() => {
    if (!open) return;
    const onPress = (e: PointerEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // (or the browser empties a search box too)
      e.preventDefault();
      // A button of the list goes with it
      if (listRef.current?.contains(document.activeElement)) inputRef.current?.focus();
      setOpen(false);
    };
    document.addEventListener("pointerdown", onPress);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPress);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // "City, Leeds": the settlement type in the interface language, then the council
  function detailOf(place: FoundPlace): string {
    const type = place.place_type ? t(`types.${TYPE_KEYS[place.place_type] ?? "other"}`) : null;
    const detail = [type, place.detail].filter(Boolean).join(", ");
    return detail ? ` · ${detail}` : "";
  }

  function choose(place: FoundPlace) {
    const box = place.bbox
      ? ([...place.bbox] as [number, number, number, number])
      : place.centre
        ? ([
            place.centre.lon - 0.02,
            place.centre.lat - 0.012,
            place.centre.lon + 0.02,
            place.centre.lat + 0.012,
          ] as [number, number, number, number])
        : null;
    // A town, a suburb or a village is opened as its neighbourhood, and not as the small area that
    // its point is in, which can be far from it in every figure (#256)
    const point = cardOf(place);
    const around = place.neighbourhood ?? null;
    const card = around ?? point;
    // It is outlined for itself now, and not as the one row of a ranking (#602)
    if (place.code) dropNumbers([place.code]);
    update((s) => ({
      ...s,
      map: {
        ...s.map,
        bbox: box ?? s.map.bbox,
        // A council, a region or a nation has no card to open here: that of the last area
        // must not stay beside it (#353). Nor must an outline: a county has no code that the
        // map could outline instead
        selected: card,
        // (a city in Northern Ireland has no neighbourhood larger than the small area at its centre)
        selected_for: card && place.code && (around || place.place_type === "City") ? { code: card, place: place.code } : null,
        highlighted: !card && place.code ? [place.code] : [],
      },
    }));
    // A small area and a postcode are answered by the card itself; for anything else the
    // Area tab says what was searched for
    const itself = place.kind === "lsoa" || place.kind === "postcode";
    setSearched(
      !itself
        ? {
            name: [place.name, place.kind === "place" && place.detail !== place.name && place.detail].filter(Boolean).join(", "),
            code: card ?? place.code ?? null,
            // The card says of a village that its centre is in the small area, unless the card
            // is of the neighbourhood of its name and the centre is next door (#565)
            within: SMALL_PLACES.includes(place.place_type ?? "") && !place.next_door,
          }
        : null,
    );
    if (card) setTab("area");
    // Its button goes with the list
    if (listRef.current?.contains(document.activeElement)) document.getElementById("tab-area")?.focus();
    typed.current = false;
    setQuery(place.name);
    setOpen(false);
  }

  return (
    <div
      ref={boxRef}
      className="relative w-full max-w-xs"
      data-testid="search"
      onBlur={(e) => {
        // Not on the way to a button of the list
        if (!boxRef.current?.contains(e.relatedTarget)) setTimeout(() => setOpen(false), 150);
      }}
    >
      <input
        ref={inputRef}
        className="input w-full text-sm"
        type="search"
        maxLength={MAX_QUERY}
        placeholder={t("placeholder")}
        aria-label={t("placeholder")}
        role="combobox"
        aria-expanded={open}
        // Only a list that exists: none while the box is closed (#216)
        aria-controls={open ? "search-results" : undefined}
        aria-activedescendant={
          open && results[active] ? `search-${active}` : undefined
        }
        value={query}
        onChange={(e) => {
          typed.current = true;
          setQuery(e.target.value);
          if (e.target.value.trim().length < 2) setOpen(false);
        }}
        onFocus={() => {
          if (results.length > 0) setOpen(true);
          else if (failed === query.trim()) setAttempt((n) => n + 1);
        }}
        onKeyDown={(e) => {
          if (!open || !results.length) return;
          if (e.key === "ArrowDown")
            setActive((a) => Math.min(a + 1, results.length - 1));
          else if (e.key === "ArrowUp") setActive((a) => Math.max(a - 1, 0));
          else if (e.key === "Enter") choose(results[active]);
          else return;
          e.preventDefault();
        }}
      />
      {open && (
        <div
          ref={listRef}
          className="absolute left-0 top-full z-30 mt-1 w-[min(26rem,calc(100vw-2rem))] overflow-hidden rounded-md border border-[var(--border)] bg-[var(--surface-1)] text-sm shadow-lg [--row:2rem] max-sm:[--row:2.75rem] pointer-coarse:[--row:2.75rem]"
          // The box keeps the focus while the list is pressed
          onMouseDown={(e) => e.preventDefault()}
        >
          <ul id="search-results" role="listbox">
            {results.length === 0 && (
              <li className={`px-3 py-2 ${failed === query.trim() ? "text-[var(--critical)]" : "text-[var(--text-muted)]"}`}>
                {failed === query.trim()
                  ? t("unavailable")
                  : found.query !== query.trim()
                  ? t("searching")
                  : manifest?.geography.active.includes("I") && looksLikeEircode(query)
                    ? t("eircode")
                    : demoCities
                      ? t("notInDemo", { cities: demoCities })
                      : t("noMatches", { coverageIn })}
              </li>
            )}
            {results.map((p, i) => (
              <li
                key={`${p.kind}-${p.code ?? p.name}-${i}`}
                id={`search-${i}`}
                role="option"
                aria-selected={i === active}
                className={`flex h-[var(--row)] cursor-pointer items-center gap-1.5 px-3 ${
                  // The wash alone is 1.1 to 1 beside the others (#373)
                  i === active ? "bg-[var(--hover)] shadow-[inset_3px_0_0_var(--focus)]" : ""
                }`}
                onMouseDown={() => choose(p)}
                onMouseEnter={() => setActive(i)}
              >
                {/* Beside its two buttons a neighbourhood has room for its name alone on a phone */}
                <span className={`flex min-w-0 items-baseline gap-x-1.5 ${p.kind === "msoa" ? "max-sm:flex-col" : ""}`}>
                  <span className={`font-medium ${p.kind === "msoa" ? "max-w-full truncate sm:shrink-0" : "shrink-0"}`}>{p.name}</span>
                  <span className="max-w-full truncate text-xs text-[var(--text-muted)]">
                    {TIERS.includes(p.kind)
                      ? capitalise(level(nationOf(p.code ?? p.lsoa21cd), p.kind))
                      : (KINDS as readonly string[]).includes(p.kind)
                        ? t(`kinds.${p.kind as (typeof KINDS)[number]}`)
                        : p.kind}
                    {p.name_en ? ` · ${p.name_en}` : ""}
                    {/* Before the council, whose end the row may cut */}
                    {p.around ? ` · ${t("around", { place: p.around })}` : ""}
                    {detailOf(p)}
                  </span>
                </span>
                {p.kind === "msoa" && p.code && <span className="ml-auto"><AreaActionsRoom compact /></span>}
              </li>
            ))}
          </ul>
          {/* Beside the list and not in it: an option can hold no button. Each lies on its row */}
          {results.map((p, i) => p.kind === "msoa" && p.code && (
            <div key={p.code} className="absolute right-3 flex h-[var(--row)] items-center" style={{ top: `calc(${i} * var(--row))` }} onMouseEnter={() => setActive(i)}>
              <AreaActions code={p.code} name={p.name} saveAs={withCouncil(p.name, p.detail)} centre={p.centre} onOpen={() => choose(p)} compact />
            </div>
          ))}
          {/* The panel says it as well, and the list can lie over it */}
          <ShortlistFull />
        </div>
      )}
    </div>
  );
}
