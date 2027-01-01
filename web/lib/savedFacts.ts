"use client";

/** The name, the council and the typical price of areas by their code, for the Shortlist's rows
 * (#405) and the chat's suggestions (#407). The page has none of them: its scores file holds
 * scores alone. */
import { useLocale } from "next-intl";
import { useEffect, useState } from "react";

import { useData } from "@/components/AppData";

import { fetchProfile } from "./api";
import { tierOf } from "./areas";
import { withCouncil } from "./cards";
import type { AreaProfile } from "./contracts.gen";

export interface Facts {
  /** By which the assistant's tools find it. A small area's own name comes first, "Leeds 044A
   * (Headingley)", with its council where that does not say it: Hillhead - 01 is in two */
  name: string;
  /** What the card is headed by */
  title: string;
  council: string;
  /** None is published for Ireland's areas */
  price: number | null;
}

/** How many are asked for at once: a list can be a hundred long */
const AT_ONCE = 4;
/** By build, language and area: a council has a name in each language */
const known = new Map<string, Facts>();

export function factsOf(code: string, profile: AreaProfile): Facts {
  // Asked for by the code of a council, and by an API from before #256 by a neighbourhood's, the
  // card is one small area's: the price is the one that a list gives the whole
  const { level, lsoa21cd, lsoa_name, neighbourhood, local_authority: council, resolved_from: whole } = profile;
  if (code !== lsoa21cd && whole) {
    const title = whole.kind === "lad" ? whole.name : withCouncil(whole.name, council);
    return { name: title, title, council, price: whole.median_price ?? null };
  }
  const title = `${neighbourhood ?? lsoa_name}, ${council}`;
  const typical = profile.key_facts.find((f) => f.id === "house_price")?.value ?? null;
  if (level === "msoa") {
    const whole = withCouncil(neighbourhood ?? lsoa_name, council);
    return { name: whole, title: whole, council, price: typical };
  }
  const own = neighbourhood ? `${lsoa_name} (${neighbourhood})` : lsoa_name;
  const price = code === lsoa21cd ? typical : null;
  return { name: lsoa_name.includes(council) ? own : `${own}, ${council}`, title, council, price };
}

/** What is known of these areas so far. One that cannot be read is left out, and asked for
 * again the next time the list is opened. */
export function useSavedFacts(codes: string[]): (code: string) => Facts | undefined {
  const { manifest, scores } = useData();
  const locale = useLocale();
  const [, setArrived] = useState(0);
  const prefix = `${manifest?.generated_at} ${locale} `;
  const wanted = scores ? codes.filter((code) => tierOf(scores, code)).join() : "";
  useEffect(() => {
    let live = true;
    const left = wanted.split(",").filter((code) => code && !known.has(prefix + code));
    const ask = async () => {
      for (let code = left.shift(); live && code; code = left.shift()) {
        try {
          known.set(prefix + code, factsOf(code, await fetchProfile(code, undefined, locale)));
          if (live) setArrived((n) => n + 1);
        } catch {
          // The row has its name and its score without it
        }
      }
    };
    for (let i = 0; i < AT_ONCE; i++) void ask();
    return () => {
      live = false;
    };
  }, [wanted, prefix, locale]);
  return (code) => known.get(prefix + code);
}
