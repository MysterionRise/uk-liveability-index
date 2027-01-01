"use client";

/** Which measures a comparison shows first, and the figures of those that its result is without
 * (#405): the API's usual table is the same for everyone, and told a retired couple of the
 * students and nothing of a pharmacy. */
import { useEffect, useState } from "react";

import { useData } from "@/components/AppData";

import { compareAreas } from "./api";
import type { Weighting } from "./areas";
import type { Comparison } from "./contracts.gen";
import type { IndicatorMeta, Manifest } from "./data";
import { onAScale } from "./format";
import { nationOf } from "./levels";
import { presetOf } from "./presetLabel";
import { DEFAULT_STATE, effectiveWeights } from "./state";

/** As many as the API takes in one question, too */
const FIRST = 8;
/** As many of one theme among them, at most */
const OF_ONE_THEME = 3;

const hasIt = (nations: string[]) => (i: IndicatorMeta) => !i.coverage || nations.some((n) => i.coverage.includes(n));

/** The measures that count in the overall, by their share of it: the weight of the theme times
 * the measure's part of the theme, over the nations of the areas, one for each area. What a
 * substitute counts is added to the measure that it stands in for, as its row comes with that
 * one. Of two that count the same, a figure that can be checked (metres, £) goes before an
 * index. */
export function byWeight(manifest: Manifest, { preset, theme_weights, indicator_weights }: Weighting, nations: string[]): string[] {
  const weights = effectiveWeights(manifest, { ...DEFAULT_STATE, preset: presetOf(preset).base, theme_weights, indicator_weights });
  const weightOf = ({ id, weight }: IndicatorMeta) => weight * (weights.indicators[id] ?? 1);
  const scored = manifest.indicators.filter((i) => i.role === "scored" && weightOf(i) > 0 && weights.themes[i.theme] > 0).filter(hasIt(nations));
  const shares = new Map<string, number>();
  for (const nation of nations) {
    const gaps = manifest.geography.nations[nation]?.theme_gaps ?? [];
    const here = scored.filter(hasIt([nation])).filter((i) => !gaps.includes(i.theme));
    const ofTheme = new Map<string, number>();
    for (const i of here) ofTheme.set(i.theme, (ofTheme.get(i.theme) ?? 0) + weightOf(i));
    const all = [...ofTheme.keys()].reduce((sum, theme) => sum + weights.themes[theme], 0);
    for (const i of here) {
      const row = i.substitute_for?.find((id) => scored.some((s) => s.id === id)) ?? i.id;
      const share = (weights.themes[i.theme] / all) * (weightOf(i) / ofTheme.get(i.theme)!);
      shares.set(row, (shares.get(row) ?? 0) + share);
    }
  }
  // To nine decimals: two sums of the same shares can differ in the last
  const shareOf = (i: IndicatorMeta) => Math.round(shares.get(i.id)! * 1e9);
  return scored
    .filter((i) => shares.has(i.id))
    .sort((a, b) => shareOf(b) - shareOf(a) || Number(onAScale(a.unit)) - Number(onAScale(b.unit)))
    .map(({ id }) => id);
}

/** A comparison with the measures that were asked for after it. */
export const withMore = (comparison: Comparison, more: Comparison[]): Comparison =>
  more.reduce(
    (all, m) => ({
      ...all,
      areas: all.areas.map((a) => ({ ...a, indicators: { ...m.areas.find((b) => b.code === a.code)?.indicators, ...a.indicators } })),
      indicator_labels: { ...all.indicator_labels, ...m.indicator_labels },
      stand_ins: { ...m.stand_ins, ...all.stand_ins },
      across_nations: { ...m.across_nations, ...all.across_nations },
      published_by: { ...m.published_by, ...all.published_by },
      estimated: { ...m.estimated, ...all.estimated },
      rows: [...(all.rows ?? []), ...(m.rows ?? []).filter((r) => !all.rows?.some((of) => of.measure === r.measure))],
    }),
    comparison,
  );

export interface ComparedRows {
  /** The comparison, with the figures that were read since */
  comparison: Comparison;
  /** The measures to show first, by id. One that is not in the comparison yet is on its way */
  first: string[];
  /** Those the reader added */
  added: string[];
  /** The others that the comparison has */
  rest: string[];
  /** What can be added: every other measure of the areas' nations */
  choice: IndicatorMeta[];
  add: (id: string) => void;
  /** The one the reader added last, once it has a row */
  last: string | null;
  error: string | null;
}

export function useComparedRows(given: Comparison): ComparedRows {
  const { manifest } = useData();
  const [more, setMore] = useState<Comparison[]>([]);
  const [asked, setAsked] = useState<string[]>([]);
  // The last request: until the reader makes another, the card shows the rows that it has
  const [failed, setFailed] = useState(false);
  const [added, setAdded] = useState<string[]>([]);
  const [last, setLast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Of what was asked for since, the reader is told of a measure without a figure that they added
  const blank = more.flatMap((m) => m.not_checked ?? []).filter((n) => added.some((id) => n.measure === `indicator:${id}`));
  const comparison = { ...withMore(given, more), not_checked: [...(given.not_checked ?? []), ...blank] };
  const codes = given.areas.map((a) => a.code).join();
  const nations = given.areas.flatMap((a) => nationOf(a.code) ?? []);
  const measures = new Map(manifest?.indicators.map((i) => [i.id, i]));
  const listed = Object.keys(comparison.indicator_labels);
  /** The rows of a measure: its own, and what stands in for it in a nation that lacks it */
  const rowsOf = (id: string) => listed.filter((row) => row === id || measures.get(row)?.substitute_for?.includes(id));
  const taken = new Set((given.measures ?? []).map((m) => m.replace("indicator:", "")));
  /** Each row once, in the first place that it has */
  const place = (ids: string[]) =>
    ids.flatMap((id) => {
      const rows = rowsOf(id);
      return (rows.length || asked.includes(id) ? rows : [id]).filter((row) => !taken.has(row) && taken.add(row));
    });

  // By the weights that the scores on the card were made with, whatever the page has by now
  const { preset, theme_weights = {}, indicator_weights = {} } = given;
  const order = manifest ? byWeight(manifest, { preset, theme_weights, indicator_weights }, nations) : [];
  // A measure without a figure in any of the areas has no row, and the next one takes its place
  const open = order.filter((id) => !taken.has(id) && (rowsOf(id).length || !(failed || asked.includes(id))));
  const themeOf = (id: string) => measures.get(id)?.theme;
  const leading = order.length
    ? open.filter((id, i) => open.slice(0, i).filter((of) => themeOf(of) === themeOf(id)).length < OF_ONE_THEME).slice(0, FIRST)
    : listed.slice(0, FIRST);
  const first = place(leading);
  const own = place(added);
  const rest = place(listed);

  const wanted = [...leading, ...added].filter((id) => !rowsOf(id).length && !asked.includes(id)).slice(0, FIRST).join();
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    const ids = wanted.split(",");
    compareAreas(codes.split(","), undefined, undefined, undefined, undefined, ids.map((id) => `indicator:${id}`)).then(
      (result) => {
        if (!live) return;
        setMore((m) => [...m, result]);
        setAsked((a) => [...a, ...ids]);
        setFailed(false);
        setError(null);
      },
      (e) => {
        if (!live) return;
        // One that the reader added can be added again
        setFailed(true);
        setAdded((a) => a.filter((id) => !ids.includes(id)));
        setError(String(e.message ?? e));
      },
    );
    return () => {
      live = false;
    };
  }, [codes, wanted]);

  return {
    comparison,
    first,
    added: own,
    rest,
    choice: (manifest?.indicators ?? []).filter((i) => i.role !== "diagnostic" && !taken.has(i.id) && !asked.includes(i.id)).filter(hasIt(nations)),
    add: (id) => {
      setAdded((a) => [...a, id]);
      setLast(id);
    },
    last: last && rowsOf(last).length ? last : null,
    error,
  };
}
