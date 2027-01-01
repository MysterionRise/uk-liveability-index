import { NextIntlClientProvider } from "next-intl";
import { Children, type ReactElement, type ReactNode, createElement, isValidElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AreaProfile } from "@/lib/contracts.gen";
import { DEFAULT_STATE, type LiveabilityState } from "@/lib/state";
import en from "@/messages/en.json";

import { AreaProfileCard } from "./AreaProfileCard";

/** What a press on each button of a card acts on (#256): the area that its figures are of. */

const page = vi.hoisted(() => ({
  state: {} as object,
  drawn: {} as { actions?: unknown; children?: unknown },
  opened: [] as unknown[],
  saved: [] as unknown[],
}));
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: null, scores: null }),
  useLiveability: () => ({ state: page.state, update: (fn: (s: object) => object) => (page.state = fn(page.state)) }),
}));
vi.mock("@/components/SavedAreas", () => ({ useSavedAreas: () => ({ toggle: (item: unknown) => page.saved.push(item) }) }));
vi.mock("@/components/genui/AreaActions", () => ({ useOpenArea: () => (code: string) => page.opened.push(code) }));
vi.mock("@/components/ui", async (original) => ({
  ...(await original<typeof import("@/components/ui")>()),
  Card: (props: { actions: unknown; children: unknown }) => {
    page.drawn = props;
    return null;
  },
}));

const PLACE = { id: "osgb4000000074574457", name: "Whitby" };
const WHOLE = "E02005795";
const PART = "E01034972";
const profile = (rest: Partial<AreaProfile>) =>
  ({
    level: "msoa", code: WHOLE, msoa21cd: WHOLE, lsoa21cd: PART, lsoa_name: "Scarborough 001F", neighbourhood: "Whitby West", local_authority: "North Yorkshire",
    nation: "E", population: 9000, preset: "balanced", overall: 62, overall_percentile: 64, themes: [], strengths: [], weaknesses: [], key_facts: [], flags: [],
    centre: { lat: 54.5, lon: -0.6 }, bbox: [-0.7, 54.4, -0.5, 54.6], centre_part: { place: PLACE, code: PART, name: "Scarborough 001F", overall: 63, themes: {} },
    ...rest,
  }) as unknown as AreaProfile;

type Element = ReactElement<Record<string, unknown>>;
/** Every element of a tree as it was written, before its components are drawn. */
const all = (node: unknown): Element[] =>
  Children.toArray(node as ReactNode).flatMap((child) => (isValidElement(child) ? [child as Element, ...all((child as Element).props.children)] : []));
function card(rest: Partial<AreaProfile> = {}) {
  renderToStaticMarkup(createElement(NextIntlClientProvider, { locale: "en", messages: en, timeZone: "Europe/London" } as never, createElement(AreaProfileCard, { profile: profile(rest) })));
  const elements = [...all(page.drawn.actions), ...all(page.drawn.children)];
  const press = (is: (e: Element) => unknown) => (elements.find(is)!.props.onClick as () => void)();
  return {
    pin: () => press((e) => e.props.title === en.Profile.showOnMap),
    star: () => press((e) => e.props.title === en.Profile.addToShortlist),
    way: () => press((e) => e.props["data-testid"] === "other-level"),
    link: elements.find((e) => "openedFor" in e.props)!.props,
  };
}

const map = () => (page.state as LiveabilityState).map;
beforeEach(() => {
  page.state = DEFAULT_STATE;
  page.opened = [];
  page.saved = [];
});

describe("the buttons of a neighbourhood's card", () => {
  it("are about the neighbourhood, and keep the place it was asked for by", () => {
    const { pin, star, way, link } = card();
    pin();
    expect([map().selected, map().selected_for]).toEqual([WHOLE, { code: WHOLE, place: PLACE.id }]);
    star();
    expect(page.saved).toEqual([{ code: WHOLE, name: "Whitby West, North Yorkshire", centre: { lat: 54.5, lon: -0.6 } }]);
    expect(link).toEqual({ code: WHOLE, openedFor: { code: WHOLE, place: PLACE.id } });
    // Only the way to the smaller one goes there
    way();
    expect(page.opened).toEqual([PART]);
  });

  it("have no place of an earlier search, where it was asked for itself", () => {
    page.state = { ...DEFAULT_STATE, map: { ...DEFAULT_STATE.map, selected_for: { code: WHOLE, place: PLACE.id } } };
    const { pin, link } = card({ centre_part: { place: null, code: "E01027839", name: "Scarborough 001B", overall: 60, themes: {} } });
    pin();
    expect([map().selected, map().selected_for]).toEqual([WHOLE, null]);
    expect(link).toEqual({ code: WHOLE, openedFor: null });
  });
});

describe("the buttons of a small area's card", () => {
  it("are about the small area, and the way back still knows the place", () => {
    const opened = { code: WHOLE, place: PLACE.id };
    page.state = { ...DEFAULT_STATE, map: { ...DEFAULT_STATE.map, selected_for: opened } };
    const { pin, star, way, link } = card({ level: "lsoa", code: PART, centre_part: null });
    pin();
    expect([map().selected, map().selected_for]).toEqual([PART, opened]);
    star();
    expect((page.saved as { code: string }[])[0].code).toBe(PART);
    expect(link).toEqual({ code: PART, openedFor: null });
    way();
    expect(page.opened).toEqual([WHOLE]);
  });
});
