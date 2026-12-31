"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useData, useLiveability } from "@/components/AppData";
import { useOpenArea } from "@/components/genui/AreaActions";
import { ComparisonTable } from "@/components/genui/ComparisonTable";
import { formatValue } from "@/components/ui";
import { compareAreas } from "@/lib/api";
import { overallOf, tierOf } from "@/lib/areas";
import { withCouncil } from "@/lib/cards";
import type { Comparison } from "@/lib/contracts.gen";
import { usePresetLabel } from "@/lib/labels";
import { nationOf, useLevelWords } from "@/lib/levels";
import { useSavedFacts } from "@/lib/savedFacts";
import type { Bbox, LiveabilityState } from "@/lib/state";

const MAX_COMPARE = 5;
// How long a removed area can be put back, ms
const UNDO_FOR = 8000;

type Item = LiveabilityState["shortlist"][number];

// 44 px to a finger
const LINK = "shrink-0 text-xs underline pointer-coarse:min-h-11 pointer-coarse:min-w-11";

/** What takes the focus of a row that goes: the area after it, or before it, or the tab. */
function neighbour(row: Element | null): HTMLElement | null {
  for (const side of ["nextElementSibling", "previousElementSibling"] as const) {
    for (let at = row?.[side]; at; at = at[side]) if (!at.matches("[data-removed]")) return at.querySelector("button");
  }
  return document.getElementById("tab-shortlist");
}

/** The line that a removed area leaves for a while. */
function Removed({ item, onUndo, onOver }: { item: Item; onUndo: () => void; onOver: (code: string) => void }) {
  const t = useTranslations("Shortlist");
  const row = useRef<HTMLLIElement>(null);
  const { code } = item;
  useEffect(() => {
    const timer = setTimeout(() => {
      if (row.current?.contains(document.activeElement)) neighbour(row.current)?.focus();
      onOver(code);
    }, UNDO_FOR);
    return () => clearTimeout(timer);
  }, [code, onOver]);
  return (
    <li ref={row} data-removed className="flex items-center gap-2 py-2 text-xs text-[var(--text-muted)]">
      <span className="min-w-0 flex-1 truncate">{item.name}</span>
      <span className="shrink-0">{t("removed")} ·</span>
      <button className={`${LINK} -ml-1 text-[var(--text-primary)]`} aria-label={t("undoNamed", { name: item.name })} onClick={onUndo}>
        {t("undo")}
      </button>
    </li>
  );
}

/** Saved areas; kept in this browser (localStorage, through the state provider) and
 * shared with the assistant. */
export function ShortlistPanel() {
  const { state, update } = useLiveability();
  const { manifest, scores } = useData();
  const t = useTranslations("Shortlist");
  const tr = useTranslations("Ranked");
  const tc = useTranslations("Comparison");
  const presetName = usePresetLabel();
  const level = useLevelWords();
  const locale = useLocale();
  const openArea = useOpenArea();
  const [comparison, setComparison] = useState<{
    key: string;
    result?: Comparison;
    error?: string;
  } | null>(null);
  // What was taken out, and the place in the list that it had: it leaves a line there for a
  // while that puts it back
  const [removed, setRemoved] = useState<{ item: Item; at: number }[]>([]);
  // The one that a screen reader is told of, until it is back in the list or its line is gone
  const [told, setTold] = useState<Item | null>(null);
  const { shortlist, preset, theme_weights, indicator_weights } = state;
  const codes = shortlist.slice(0, MAX_COMPARE).map((i) => i.code);
  const key = `${codes.join(",")}|${state.preset}|${JSON.stringify(state.theme_weights)}|${JSON.stringify(state.indicator_weights)}`;
  const saved = shortlist.map((i) => i.code);
  const facts = useSavedFacts(saved);
  const overalls = useMemo(
    () => (manifest && scores ? overallOf(shortlist.map((i) => i.code), { preset, theme_weights, indicator_weights }, manifest, scores) : null),
    [shortlist, preset, theme_weights, indicator_weights, manifest, scores],
  );
  const adjusted = Object.keys(theme_weights).length > 0 || Object.keys(indicator_weights).length > 0;

  // Each removed area at the place it had, unless it has been saved again since
  const rows: { item: Item; gone: boolean }[] = shortlist.map((item) => ({ item, gone: false }));
  for (const { item, at } of removed.filter((r) => !saved.includes(r.item.code)).sort((a, b) => a.at - b.at)) {
    rows.splice(at, 0, { item, gone: true });
  }
  // An area that is put back takes the focus of the button that did it
  const list = useRef<HTMLUListElement>(null);
  const back = useRef<string | null>(null);
  useEffect(() => {
    if (!back.current) return;
    list.current?.querySelector<HTMLElement>(`[data-code="${back.current}"] button`)?.focus();
    back.current = null;
  }, [shortlist]);
  // Its line is gone, and the lines after it are one place further up
  const over = useCallback(
    (code: string) => {
      setTold((item) => (item?.code === code ? null : item));
      setRemoved((was) => {
        const at = was.find((r) => r.item.code === code)?.at ?? 0;
        return was.filter((r) => r.item.code !== code).map((r) => (r.at > at ? { ...r, at: r.at - 1 } : r));
      });
    },
    [],
  );

  if (rows.length === 0) {
    return (
      <p className="p-4 text-sm text-[var(--text-secondary)]">{t("empty")}</p>
    );
  }
  const current = comparison?.key === key ? comparison : null;
  const remove = (item: Item, row: Element | null) => {
    // This button goes with its area, so the focus goes to the area that takes its place, or
    // to the tab when that was the last one (#372)
    neighbour(row)?.focus();
    const at = rows.findIndex((r) => r.item.code === item.code);
    setRemoved((was) => [...was.filter((r) => r.item.code !== item.code), { item, at }]);
    setTold(item);
    update((s) => ({ ...s, shortlist: s.shortlist.filter((i) => i.code !== item.code) }));
  };
  const putBack = (item: Item) => {
    // Before the areas that came after it, as many of them as are still there
    const at = rows.slice(0, rows.findIndex((r) => r.item.code === item.code)).filter((r) => !r.gone).length;
    back.current = item.code;
    setRemoved((was) => was.filter((r) => r.item.code !== item.code));
    setTold(null);
    update((s) => ({ ...s, shortlist: [...s.shortlist.slice(0, at), item, ...s.shortlist.slice(at)] }));
  };
  return (
    <div className="p-2">
      <p className="sr-only" role="status">{told && !saved.includes(told.code) ? t("removedNamed", { name: told.name }) : ""}</p>
      {overalls && overalls.size > 0 && (
        <p className="pb-1 text-xs text-[var(--text-muted)]" data-testid="shortlist-weighting">
          {tc("subtitle", { preset: adjusted ? presetName(`${preset} (adjusted)`) : presetName(preset) })}
        </p>
      )}
      <ul
        className="divide-y divide-[var(--border)] text-sm"
        data-testid="shortlist"
        ref={list}
      >
        {rows.map(({ item, gone }) => {
          if (gone) return <Removed key={`${item.code} removed`} item={item} onUndo={() => putBack(item)} onOver={over} />;
          const tier = scores ? tierOf(scores, item.code) : undefined;
          const overall = overalls?.get(item.code);
          const { council, price } = facts(item.code) ?? {};
          return (
            <li key={item.code} data-code={item.code} className="flex items-baseline gap-3 py-2">
              <button
                className="min-w-0 flex-1 text-left"
                onClick={() => {
                  const { centre } = item;
                  const box = centre && { bbox: [centre.lon - 0.02, centre.lat - 0.012, centre.lon + 0.02, centre.lat + 0.012] as Bbox };
                  // An area that this build does not have is only shown on the map
                  if (tier) openArea(item.code, box ?? {});
                  else update((s) => ({ ...s, map: { ...s.map, ...box } }));
                }}
              >
                <span className="flex items-baseline justify-between gap-2">
                  <span className="min-w-0 font-medium wrap-anywhere">{item.name}</span>
                  {overall != null && (
                    <span className="text-base font-semibold tabular-nums" data-testid="saved-score">
                      <span aria-hidden>{overall.toFixed(0)}</span>
                      <span className="sr-only">{tr("overallScore", { score: overall.toFixed(0) })}</span>
                    </span>
                  )}
                </span>
                {tier && (
                  <span className="flex flex-wrap items-baseline gap-x-1.5 text-xs text-[var(--text-secondary)]" data-testid="saved-facts">
                    <span className="rounded border border-[var(--border)] px-1 text-[10px]">{level(nationOf(item.code), tier)}</span>
                    {tier !== "lad" && council && withCouncil(item.name, council) !== item.name && <span>{council}</span>}
                    {price != null && <span>{tr("typicalPrice", { price: formatValue(price, "£", locale) })}</span>}
                  </span>
                )}
                {item.note && (
                  <span className="block truncate text-xs text-[var(--text-secondary)]">
                    {item.note}
                  </span>
                )}
              </button>
              <button
                className={`${LINK} text-[var(--text-muted)]`}
                onClick={(e) => remove(item, e.currentTarget.closest("li"))}
              >
                {t("remove")}
              </button>
            </li>
          );
        })}
      </ul>
      {codes.length >= 2 && (
        <div className="mt-2">
          <button
            className="btn"
            data-testid="compare-shortlist"
            onClick={() =>
              compareAreas(codes, state.preset, locale, state.theme_weights, state.indicator_weights)
                .then((result) => setComparison({ key, result }))
                .catch((e) =>
                  setComparison({ key, error: String(e.message ?? e) }),
                )
            }
          >
            {codes.length === state.shortlist.length ? t("compareThese") : t("compareFirst", { count: MAX_COMPARE })}
          </button>
          {current?.error && (
            <p className="mt-2 text-xs text-[var(--critical)]">
              {t("compareError", { error: current.error })}
            </p>
          )}
          {current?.result && (
            <div className="mt-2">
              <ComparisonTable comparison={current.result} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
