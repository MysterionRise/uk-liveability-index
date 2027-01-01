"use client";


/**
 * Generative UI: one renderer per assistant tool. The assistant's tool results are
 * typed (contracts.gen.ts), so each call becomes a component in the chat. This file is
 * the only place that knows about CopilotKit's renderer API.
 */
import { useRenderTool } from "@copilotkit/react-core/v2";
import { useTranslations } from "next-intl";
import { useEffect } from "react";
import { catchError } from "next/error";
import { z } from "zod";

import { useIsOnItsWay } from "@/components/Conversation";
import { AreaProfileCard } from "@/components/genui/AreaProfileCard";
import { ComparisonTable } from "@/components/genui/ComparisonTable";
import { Foldable } from "@/components/genui/Foldable";
import { MethodExplainer } from "@/components/genui/MethodExplainer";
import { PoiList } from "@/components/genui/PoiList";
import { RankedList } from "@/components/genui/RankedList";
import { type SqlData, SqlResult } from "@/components/genui/SqlResult";
import { parseResult } from "@/components/ui";
import { useLabels } from "@/lib/labels";
import type { AreaProfile, Comparison, Explanation, IndicatorInfo, Place, PoiResult, RankResult, WeightProfile } from "@/lib/contracts.gen";
import { dropNumbers } from "@/lib/rankings";

const anyArgs = z.record(z.string(), z.unknown());

const TOOLS = [
  "rank_areas", "get_area_profile", "compare_areas", "nearest_pois", "explain_score", "set_weights",
  "show_on_map", "run_sql", "search_place", "list_indicators", "add_to_shortlist", "remove_from_shortlist",
  "set_profile",
] as const;

/** A call without a result. Once the run it belongs to is over, none will come: the dot of a
 * question that was stopped or cut off went on beating for the rest of the conversation (#295). */
function Pending({ name, call }: { name: string; call: string }) {
  const t = useTranslations("Registry");
  const onItsWay = useIsOnItsWay(call);
  if (!onItsWay) return <NoResult name={name} />;
  const known = (TOOLS as readonly string[]).includes(name);
  return (
    <div className="my-1 inline-flex items-center gap-2 rounded-full border border-[var(--border)] px-2.5 py-1 text-xs text-[var(--text-secondary)]">
      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
      {known ? t(`working.${name as (typeof TOOLS)[number]}`) : t("running", { name })}
    </div>
  );
}

function Chip({ children }: { children: React.ReactNode }) {
  return (
    <div className="my-1 inline-flex flex-wrap items-center gap-1 rounded-full border border-[var(--border)] px-2.5 py-1 text-xs text-[var(--text-secondary)]">
      {children}
    </div>
  );
}

function NoResult({ name, result }: { name: string; result?: unknown }) {
  const t = useTranslations("Registry");
  useEffect(() => {
    if (result !== undefined) console.warn(`${name}: there is no card for this result`, result);
  }, [name, result]);
  return <Chip>{t("noResult", { name })}</Chip>;
}

/** Holds a card that its result does not fit. The result stays in the conversation, so there
 * is no trying again: the chip stands for the card, and the page for itself (#383). */
const CardBoundary = catchError(NoResult);

/** Around everything of ours in the chat, so that it looks as it does in the panel's other
 * tabs: CopilotKit gives two of our colours' names to colours of its own (globals.css, #567). */
function OwnColours({ children }: { children: React.ReactNode }) {
  return <div className="own-colours contents">{children}</div>;
}

/**
 * Register one renderer: pending chip while running, the component once there's a result.
 * `fits` looks for what the card can't do without: the relay closes a call that was cut off
 * with a result of its own ({"status": "error", …}), which has none of it.
 */
function useToolCard<T>(
  name: string,
  fits: (result: Partial<T>) => boolean,
  render: (result: T, args: Record<string, unknown>) => React.ReactElement | null,
) {
  useRenderTool(
    {
      name,
      parameters: anyArgs,
      render: ({ status, result, parameters, toolCallId }) => {
        if (status !== "complete") return <OwnColours><Pending name={name} call={toolCallId} /></OwnColours>;
        const data = parseResult<T>(result);
        // A tool that asked the model to retry returns plain text, not a result: the
        // model's next call carries the card, so nothing is shown for this one
        if (data == null) return typeof result === "string" && result.trim() ? null : <OwnColours><NoResult name={name} /></OwnColours>;
        if (!fits(data)) return <OwnColours><NoResult name={name} result={result} /></OwnColours>;
        return (
          <OwnColours>
            <Foldable call={toolCallId}>
              <CardBoundary name={name}>{render(data, (parameters ?? {}) as Record<string, unknown>)}</CardBoundary>
            </Foldable>
          </OwnColours>
        );
      },
    },
    [],
  );
}

/** The areas of a comparison are outlined and in no order, also where a ranking had the same (#602). */
function Compared({ comparison }: { comparison: Comparison }) {
  const codes = comparison.areas.map((a) => a.code).join();
  useEffect(() => dropNumbers(codes.split(",")), [codes]);
  return <ComparisonTable comparison={comparison} />;
}

function WeightsChip({ w }: { w: { preset: string; theme_weights: Record<string, number> } }) {
  const t = useTranslations("Registry");
  const labels = useLabels();
  return (
    <Chip>
      {t("weightsSet")} <strong className="font-medium text-[var(--text-primary)]">{labels.preset(w.preset)}</strong>
      {Object.entries(w.theme_weights)
        .filter(([, v]) => v !== 1)
        .map(([theme, v]) => (
          <span key={theme}>· {labels.theme(theme)} ×{v}</span>
        ))}
    </Chip>
  );
}

function ProfileChip({ profile }: { profile: WeightProfile }) {
  const t = useTranslations("Registry");
  return (
    <Chip>
      {t("profileSet")} <strong className="font-medium text-[var(--text-primary)]">{profile.name}</strong>
      <span>· {profile.rationale}</span>
    </Chip>
  );
}

function MapChip({ layer }: { layer: string }) {
  const t = useTranslations("Registry");
  const labels = useLabels();
  const [kind, id] = layer.includes(":") ? layer.split(":", 2) : ["overall", layer];
  const name = kind === "theme" ? labels.theme(id) : kind === "indicator" ? labels.indicator(id) : layer;
  return <Chip>{t("mapUpdated", { layer: name })}</Chip>;
}

function ShortlistChip({ count }: { count: number }) {
  const t = useTranslations("Registry");
  return <Chip>{t("shortlistSaved", { count })}</Chip>;
}

function FoundChip({ places }: { places: Place[] }) {
  const t = useTranslations("Registry");
  return (
    <Chip>
      {t("found", {
        places: places.slice(0, 3).map((p) => `${p.name}${p.detail ? ` (${p.detail})` : ""}`).join("; ") || t("nothing"),
      })}
    </Chip>
  );
}

function IndicatorsChip({ items }: { items: Pick<IndicatorInfo, "id" | "role">[] }) {
  const t = useTranslations("Registry");
  const labels = useLabels();
  return (
    <details className="my-1 text-xs">
      <summary className="cursor-pointer text-[var(--text-secondary)]">{t("indicatorsCount", { count: items.length })}</summary>
      <ul className="mt-1 space-y-1">
        {items.map((i) => (
          <li key={i.id}>
            <span className="font-medium">{labels.indicator(i.id)}</span>{" "}
            <span className="text-[var(--text-muted)]">({i.role}, {labels.unit(i.id)})</span>
            <div className="text-[var(--text-secondary)]">{labels.indicatorDescription(i.id)}</div>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** Each tool's card. The renderers are registered once, so every chip is a component
 * of its own: it reads the language and the catalogue through hooks when it renders. */
export function GenerativeUI() {
  const list = Array.isArray;
  useToolCard<RankResult>("rank_areas", (r) => list(r.results), (r) => <RankedList result={r} />);
  useToolCard<AreaProfile>("get_area_profile", (p) => Boolean(p.lsoa21cd) && list(p.themes), (p) => <AreaProfileCard profile={p} />);
  useToolCard<Comparison>("compare_areas", (c) => list(c.areas), (c) => <Compared comparison={c} />);
  useToolCard<PoiResult>("nearest_pois", (r) => list(r.pois), (r) => <PoiList result={r} />);
  useToolCard<Explanation>("explain_score", (e) => list(e.contributions), (e) => <MethodExplainer explanation={e} />);
  useToolCard<SqlData>("run_sql", (d) => list(d.rows) && list(d.columns), (d, args) => <SqlResult data={d} query={String(args.query ?? "")} />);
  useToolCard<{ preset: string; theme_weights: Record<string, number> }>("set_weights", (w) => Boolean(w.preset && w.theme_weights), (w) => <WeightsChip w={w} />);
  useToolCard<WeightProfile>("set_profile", (p) => Boolean(p.name), (p) => <ProfileChip profile={p} />);
  useToolCard<{ layer: string }>("show_on_map", (m) => Boolean(m.layer), (m) => <MapChip layer={m.layer} />);
  useToolCard<{ shortlist: unknown[] }>("add_to_shortlist", (r) => list(r.shortlist), (r) => <ShortlistChip count={r.shortlist.length} />);
  useToolCard<{ shortlist: unknown[] }>("remove_from_shortlist", (r) => list(r.shortlist), (r) => <ShortlistChip count={r.shortlist.length} />);
  useToolCard<Place[]>("search_place", list, (places) => <FoundChip places={places} />);
  useToolCard<Pick<IndicatorInfo, "id" | "role">[]>("list_indicators", list, (items) => <IndicatorsChip items={items} />);
  return null;
}
