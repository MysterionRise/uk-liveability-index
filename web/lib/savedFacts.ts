"use client";

/** The council and the typical price of saved areas, for the Shortlist's rows (#405). The page
 * has neither: its scores file holds scores alone, and a saved area its name and code. */
import { useLocale } from "next-intl";
import { useEffect, useState } from "react";

import { useData } from "@/components/AppData";

import { fetchProfile } from "./api";
import { tierOf } from "./areas";
import type { AreaProfile } from "./contracts.gen";

export interface Facts {
  council: string;
  /** None is published for Ireland's areas */
  price: number | null;
}

/** How many are asked for at once: a list can be a hundred long */
const AT_ONCE = 4;
/** By build, language and area: a council has a name in each language */
const known = new Map<string, Facts>();

export function factsOf(code: string, profile: AreaProfile): Facts {
  // Asked for by the code of a neighbourhood or a council, the card is one small area's: the
  // price is the one that a list gives the whole
  const price =
    code === profile.lsoa21cd ? profile.key_facts.find((f) => f.id === "house_price")?.value : profile.resolved_from?.median_price;
  return { council: profile.local_authority, price: price ?? null };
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
