"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { useData, useLiveability } from "@/components/AppData";
import { usePanel } from "@/components/PanelContext";
import { ProfileBox } from "@/components/ProfileBox";
import { searchPlaces } from "@/lib/api";
import { useCoverageIn, useDemoCities } from "@/lib/copy";
import { useLabels } from "@/lib/labels";
import { bboxOf } from "@/lib/state";

const KEY = "lix.welcomed";
const listeners = new Set<() => void>();

function readWelcomed(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return true; // storage blocked: don't nag on every visit
  }
}

/** Whether the welcome card has been dismissed (true on the server, so nothing flashes). */
export function useWelcomed(): boolean {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    readWelcomed,
    () => true,
  );
}

function dismiss() {
  try {
    localStorage.setItem(KEY, "1");
  } catch {
    /* ignore */
  }
  listeners.forEach((l) => l());
}

// Persona labels live in the catalogue, so the card can show before the manifest
// arrives (it is the largest text on a first visit) and in the interface language
const PERSONAS = ["family", "young_professional", "retiree", "commuter", "balanced"] as const;

// Where there is no room for the card beside the panel it is a sheet over the whole page
// (`sheet:` in globals.css): on the map's part of a phone it covered the tabs (#513)
const SHEET = "(width < 48rem), (height < 500px)";

/** First visit: pick who you are, or say it in a sentence (sets the weights), and how
 * to read the map. On the demo dataset, also where to look: its cities, a click away. */
export function Onboarding() {
  const { manifest } = useData();
  const { update } = useLiveability();
  const { setTab } = usePanel();
  const t = useTranslations("Onboarding");
  const coverageIn = useCoverageIn();
  const labels = useLabels();
  const welcomed = useWelcomed();
  // The demo opens on two countries with six small clusters of colour (#239). A city's
  // button takes the map to its council, whose box the API's search gives, as it does
  // for a search result; the card stays, so who is looking can still be chosen, unless it
  // is a sheet over the map
  const cities = useDemoCities();
  const [city, setCity] = useState<string | null>(null);
  const wanted = useRef<string | null>(null);
  const goTo = (council: string) => {
    wanted.current = council;
    setCity(council);
    searchPlaces(council)
      .then((places) => {
        const bbox = bboxOf(places.find((p) => p.code === council)?.bbox);
        // Two quick clicks: the answer to the first must not move the map last
        if (wanted.current !== council) return;
        if (!bbox) return setCity(null);
        update((s) => ({ ...s, map: { ...s.map, bbox } }));
        // The sheet would hide where the map goes
        if (window.matchMedia(SHEET).matches) dismiss();
      })
      .catch(() => wanted.current === council && setCity(null));
  };
  // Escape closes the dialog, as a dialog should (#188); while it is open, Tab cycles
  // within it, and closing it hands the focus back to where it was (#216)
  useEffect(() => {
    if (welcomed) return;
    const dialog = () => document.querySelector<HTMLElement>('[data-testid="onboarding"]');
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        dismiss();
        return;
      }
      const box = dialog();
      if (e.key !== "Tab" || !box) return;
      const items = Array.from(
        box.querySelectorAll<HTMLElement>("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])"),
      ).filter((el) => !el.hasAttribute("disabled"));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const inside = box.contains(document.activeElement);
      if (e.shiftKey && (document.activeElement === first || !inside)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (document.activeElement === last || !inside)) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    // A dialog takes the focus when it opens: the first persona, not the page behind
    // (and not a demo city, which is there or not by whether the manifest came first)
    // Without a scroll to it, or a low screen's card opened past its first sentence
    dialog()?.querySelector<HTMLElement>('[data-testid^="persona-"]')?.focus({ preventScroll: true });
    return () => {
      window.removeEventListener("keydown", onKey);
      const back =
        before && before !== document.body && document.contains(before)
          ? before
          : document.querySelector<HTMLElement>('[data-testid="search"] input');
      back?.focus();
    };
  }, [welcomed]);
  if (welcomed) return null;
  const presets = PERSONAS.filter((p) => !manifest || manifest.presets[p]);

  return (
    <>
      {/* A tap beside the sheet does nothing, for that the card is closed is kept for good; nor
          does it take the focus out of the card */}
      <div
        className="fixed inset-0 z-[40] hidden bg-black/50 sheet:block print:hidden"
        data-testid="onboarding-shade"
        onMouseDown={(e) => e.preventDefault()}
      />
      <div
        className="absolute left-3 top-3 z-[25] flex max-h-[calc(100%-1.5rem)] w-[min(22rem,calc(100%-1.5rem))] flex-col rounded-lg border border-[var(--border)] bg-[var(--surface-1)] shadow-lg sheet:fixed sheet:right-3 sheet:z-[41] sheet:mx-auto sheet:max-h-[calc(100dvh-1.5rem)]"
        role="dialog"
        aria-modal="true"
        aria-labelledby="welcome-title"
        data-testid="onboarding"
      >
        <div className="flex items-baseline justify-between gap-3 px-4 pt-4">
          <h2 id="welcome-title" className="text-sm font-semibold">
            {t("title")}
          </h2>
          {/* In view at every size, also when the rest is scrolled */}
          <button className="-my-1 shrink-0 py-1 text-xs text-[var(--text-secondary)] underline" onClick={dismiss}>
            {t("skip")}
          </button>
        </div>
        <div className="min-h-0 overflow-y-auto overscroll-contain px-4 pb-4">
          {/* On the demo the card speaks for the demo's cities, not for every neighbourhood of
              the countries they are in (#239) */}
          <p className="mt-1 text-xs text-[var(--text-secondary)]" data-testid="welcome-blurb">
            {cities.length > 0
              ? t("blurbDemo", { coverageIn, count: cities.length })
              : t("blurb", { coverageIn })}
          </p>
          {cities.length > 0 && (
            <div
              className="mt-3 flex flex-wrap items-center gap-1.5"
              role="group"
              aria-labelledby="demo-cities-label"
              data-testid="demo-cities"
            >
              <span id="demo-cities-label" className="text-xs font-medium text-[var(--text-secondary)]">
                {t("demoCovers")}
              </span>
              {cities.map((c) => (
                <button
                  key={c.council}
                  className="btn text-xs"
                  data-testid={`demo-city-${c.city}`}
                  aria-pressed={city === c.council}
                  onClick={() => goTo(c.council)}
                >
                  {c.name}
                </button>
              ))}
            </div>
          )}
          <p className="mt-3 text-xs font-medium text-[var(--text-secondary)]">{t("whoIsLooking")}</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {presets.map((id) => (
              <button
                key={id}
                className="btn text-xs"
                data-testid={`persona-${id}`}
                title={manifest ? labels.presetDescription(id) : undefined}
                onClick={() => {
                  update((s) => ({ ...s, preset: id, theme_weights: {}, indicator_weights: {}, profile: null }));
                  dismiss();
                }}
              >
                {t(`personas.${id}`)}
              </button>
            ))}
          </div>
          <p className="mt-3 text-xs font-medium text-[var(--text-secondary)]">{t("orDescribe")}</p>
          <div className="mt-1.5">
            <ProfileBox
              compact
              onDone={() => {
                dismiss();
                setTab("weights");
              }}
            />
          </div>
        </div>
      </div>
    </>
  );
}
