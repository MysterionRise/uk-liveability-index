"use client";

/** Which measures a comparison shows first, and the figures of those that its result is without
 * (#405): the API's usual table is the same for everyone, and told a retired couple of the
 * students and nothing of a pharmacy. */
import { useEffect, useState } from "react";

import { useData, useLiveability } from "@/components/AppData";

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

const hasIt = (nations: string[]) => (i: IndicatorMeta) => !i.coverage || nations.some((n) => i.coverage.includes(n));

/** The scored measures that one of these nations has, those to show first at the front. Each
 * theme has rows by its weight: the second of a theme that weighs 2 stands level with the first
 * of one that weighs 1. Within a theme they go by their own weight, and of two that weigh the
 * same a figure that can be checked (metres, £) goes before an index. */
export function byWeight(manifest: Manifest, { preset, theme_weights, indicator_weights }: Weighting, nations: string[]): string[] {
  const { base, adjusted } = presetOf(preset);
  const weights = effectiveWeights(manifest, { ...DEFAULT_STATE, preset: base, ...(adjusted ? { theme_weights, indicator_weights } : {}) });
  const weightOf = ({ id, weight }: IndicatorMeta) => weight * (weights.indicators[id] ?? 1);
  const scored = manifest.indicators.filter((i) => i.role === "scored" && weightOf(i) > 0).filter(hasIt(nations));
  // A substitute comes with the measure that it stands in for
  const own = scored.filter((i) => !i.substitute_for?.some((id) => scored.some((s) => s.id === id)));
  return Object.keys(manifest.themes)
    .flatMap((theme) =>
      own
        .filter((i) => i.theme === theme)
        .sort((a, b) => weightOf(b) - weightOf(a) || Number(onAScale(a.unit)) - Number(onAScale(b.unit)))
        .map(({ id }, nth) => ({ id, nth, share: (weights.themes[theme] ?? 0) / (nth + 1) })),
    )
    .filter(({ share }) => share > 0)
    .sort((a, b) => b.share - a.share || a.nth - b.nth)
    .map(({ id }) => id);
}

/** A comparison with the measures that were asked for after it. */
const withMore = (comparison: Comparison, more: Comparison[]): Comparison =>
  more.reduce(
    (all, m) => ({
      ...all,
      areas: all.areas.map((a) => ({ ...a, indicators: { ...m.areas.find((b) => b.code === a.code)?.indicators, ...a.indicators } })),
      indicator_labels: { ...all.indicator_labels, ...m.indicator_labels },
      stand_ins: { ...m.stand_ins, ...all.stand_ins },
      across_nations: { ...m.across_nations, ...all.across_nations },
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
  error: string | null;
}

export function useComparedRows(given: Comparison): ComparedRows {
  const { manifest } = useData();
  const { state } = useLiveability();
  // The weights that the scores on the card were made with: it stays when they are changed
  const [{ theme_weights, indicator_weights }] = useState(state);
  const [more, setMore] = useState<Comparison[]>([]);
  const [asked, setAsked] = useState<string[]>([]);
  const [failed, setFailed] = useState<string[]>([]);
  const [added, setAdded] = useState<string[]>([]);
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
  const tried = (id: string) => asked.includes(id) || failed.includes(id);
  const taken = new Set((given.measures ?? []).map((m) => m.replace("indicator:", "")));
  /** Each row once, in the first place that it has */
  const place = (ids: string[]) =>
    ids.flatMap((id) => {
      const rows = rowsOf(id);
      return (rows.length || tried(id) ? rows : [id]).filter((row) => !taken.has(row) && taken.add(row));
    });

  const order = manifest ? byWeight(manifest, { preset: given.preset, theme_weights, indicator_weights }, nations) : [];
  // A measure without a figure in any of the areas has no row, and the next one takes its place
  const open = [...new Set([...order, ...listed])].filter((id) => !taken.has(id) && (rowsOf(id).length || !tried(id)));
  const leading = open.slice(0, FIRST);
  const first = place(leading);
  const own = place(added);
  const rest = place(listed);

  const wanted = [...leading, ...added].filter((id) => !rowsOf(id).length && !tried(id)).slice(0, FIRST).join();
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    const ids = wanted.split(",");
    compareAreas(codes.split(","), undefined, undefined, undefined, undefined, ids.map((id) => `indicator:${id}`)).then(
      (result) => {
        if (!live) return;
        setMore((m) => [...m, result]);
        setAsked((a) => [...a, ...ids]);
        setError(null);
      },
      (e) => {
        if (!live) return;
        // The rows that the comparison came with take their places, and one that the reader
        // added can be added again
        setFailed((f) => [...f, ...ids]);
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
      setFailed((f) => f.filter((of) => of !== id));
      setAdded((a) => [...a, id]);
    },
    error,
  };
}
