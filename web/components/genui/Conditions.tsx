"use client";

import { useTranslations } from "next-intl";
import { Fragment, useId, useLayoutEffect, useRef, useState } from "react";

import { AreaActions, useOpenArea } from "@/components/genui/AreaActions";
import { Chevron } from "@/components/ui";
import { withCouncil } from "@/lib/cards";
import type { Measured, NearMiss, RankFilter, RankedArea } from "@/lib/contracts.gen";
import { heldTo, isOurs, useMeasureWords } from "@/lib/measures";

/** Whether a list takes more than a third of the height of the panel that it is in, which on a
 * small phone leaves no room for the first row after it. It is measured where it lies, also
 * while it is folded. */
function useTooTall() {
  const list = useRef<HTMLUListElement>(null);
  const [tall, setTall] = useState(false);
  useLayoutEffect(() => {
    if (!list.current) return;
    // Only when its width or its content changes: a phone's keyboard makes the window lower
    const look = ([{ target }]: { target: Element }[]) => {
      const { height } = target.getBoundingClientRect();
      const room = target.closest('[role="tabpanel"]')?.clientHeight || window.innerHeight;
      if (height) setTall(height > room / 3);
    };
    look([{ target: list.current }]);
    const observer = new ResizeObserver(look);
    observer.observe(list.current);
    return () => observer.disconnect();
  }, []);
  return { list, tall };
}

/** A price and a rent that will do in place of each other are one: whether this is the second of
 * the two, which stands behind an "or". */
export const isOther = (f: RankFilter, filters: RankFilter[]): boolean =>
  filters.slice(0, filters.indexOf(f)).some(({ measure }) => measure === f.or_else);

/** What every area of a ranking meets: a line for each condition with its limit, whether that
 * limit is ours or the budget of the reader's profile, and how many areas meet it whatever the
 * others do (#489). The model leaves one out in about one reply in ten, so they are all here. */
export function Conditions({ filters, total }: { filters: RankFilter[]; total: number }) {
  const t = useTranslations("Ranked");
  const words = useMeasureWords();
  const id = useId();
  const { list, tall } = useTooTall();
  const [opened, setOpened] = useState(false);
  const folded = tall && !opened;
  const ours = filters.filter(isOurs).length;
  const count = `${t("conditions", { count: filters.filter((f) => !isOther(f, filters)).length })}${ours ? ` · ${t("ourChoice")}: ${ours}` : ""}`;
  return (
    <div className="mb-2 text-xs text-[var(--text-secondary)]" data-testid="conditions">
      <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] pb-1 text-[var(--text-muted)]">
        {tall ? (
          <button
            type="button"
            aria-expanded={opened}
            aria-controls={id}
            onClick={() => setOpened(!opened)}
            className="flex min-h-6 flex-1 items-center justify-between gap-2 text-left pointer-coarse:min-h-11"
          >
            {count}
            <Chevron open={opened} />
          </button>
        ) : (
          <span>{count}</span>
        )}
        {!folded && <span className="max-w-1/2 text-right">{t("meetsOf", { total })}</span>}
      </div>
      <div className={folded ? "invisible h-0 overflow-hidden" : ""}>
        <ul id={id} ref={list}>
          {filters.map((f) => (
            <li key={f.measure} className="flex items-baseline justify-between gap-3 pt-1">
              <span className="min-w-0 wrap-anywhere">
                {isOther(f, filters) && <span className="text-[var(--text-muted)]">{t("or")} </span>}
                {words.condition(f)}
                {/* Of a range with one end that was asked for, the other one: "8% – 15% · our choice: 8%" */}
                {isOurs(f) && (
                  <span className="text-[var(--text-muted)]">
                    {" · "}
                    {[t("ourChoice"), words.ourEnd(f)].filter(Boolean).join(": ")}
                  </span>
                )}
                {f.from_profile && <span className="text-[var(--text-muted)]"> · {t("yourBudget")}</span>}
              </span>
              {f.met != null && (
                <span className="shrink-0 font-medium tabular-nums text-[var(--text-primary)]">
                  <span aria-hidden>{f.met.toLocaleString("en-GB")}</span>
                  <span className="sr-only">{t("matchedOf", { count: f.met, total })}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** Whether only some of the small areas of a listed area meet a condition that it meets itself. */
export const inPart = (measure: string, r: Pick<RankedArea, "measures">): boolean => {
  const { parts_met: met, parts } = r.measures?.[measure] ?? {};
  return met != null && parts != null && met < parts;
};

/** Of a price and a rent of which one is enough, whether this is the one that the area is over */
export const isOver = (f: RankFilter | undefined, r: Pick<RankedArea, "meets">): boolean =>
  !!f?.or_else && !r.meets?.includes(f.measure);

/** What a row says of an area under its name. The score and the measure that the list is ranked
 * by stand at its right already: they are only here where they hold for a part of the area, or
 * where it is on the list for another reason. */
export const figuresOf = (shown: Measured[], sortBy: string, area: RankedArea, filters: RankFilter[] = []): Measured[] =>
  shown.filter(
    ({ measure }) =>
      (measure !== sortBy && measure !== "overall") || inPart(measure, area) || isOver(filters.find((f) => f.measure === measure), area),
  );

/** A listed area's figures for what was asked of it: in one column where the card is narrow. A
 * figure that leaves its name no room goes under it, and no word is broken that fits on a line. */
export function Figures({ id, figures, filters, area }: {
  id: string;
  figures: Measured[];
  filters: RankFilter[];
  area: RankedArea;
}) {
  const t = useTranslations("Ranked");
  const tq = useTranslations("Quality");
  const words = useMeasureWords();
  return (
    <dl
      id={id}
      data-testid="figures"
      className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,14rem),1fr))] gap-x-3 gap-y-0.5 pb-1 pl-8 text-xs text-[var(--text-secondary)]"
    >
      {figures.map((m) => {
        const { value, parts, parts_met: met } = area.measures?.[m.measure] ?? {};
        const condition = filters.find((f) => f.measure === m.measure);
        const limits = condition && heldTo(condition, area.code);
        const over = isOver(limits, area);
        // The unit of a condition is in its line above
        const unit = limits ? "" : words.unit(m);
        const marks = [
          area.estimated?.includes(m.measure) && tq("imputed"),
          inPart(m.measure, area) && t("parts", { met: met!, parts: parts! }),
          limits && value != null && over && words.missed(limits, value),
        ].filter(Boolean);
        return (
          <div key={m.measure} className="flex flex-wrap items-baseline gap-x-2">
            <dt className="max-w-full grow basis-24 wrap-break-word">{words.name(m.measure, m.label)}</dt>
            <dd className="ml-auto max-w-full text-right tabular-nums">
              <span className="font-medium text-[var(--text-primary)]">{value == null ? "–" : words.figure(m, value, limits, over)}</span>
              {value != null && unit && ` ${unit}`}
              {marks.length > 0 && (
                <span className="block text-[10px]">
                  {/* A line ends between two of them, and not between a limit and its amount */}
                  {marks.map((mark, i) => <Fragment key={i}>{i > 0 && " · "}<span className="inline-block">{mark}</span></Fragment>)}
                </span>
              )}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

/** The areas that come closest to meeting every condition, each with the figures it misses by. */
export function NearMisses({ areas, filters }: { areas: NearMiss[]; filters: RankFilter[] }) {
  const t = useTranslations("Ranked");
  const tq = useTranslations("Quality");
  const words = useMeasureWords();
  const openArea = useOpenArea();
  return (
    <section className="mt-3" data-testid="near-misses">
      <h4 className="text-xs font-semibold">{t("nearMisses")}</h4>
      <ul className="divide-y divide-[var(--border)]">
        {areas.map((a) => (
          <li key={a.code} className="flex flex-wrap items-center gap-x-2 py-1.5 text-xs text-[var(--text-secondary)]">
            <div className="min-w-0 flex-auto">
              <p>
                <span className="text-sm font-medium text-[var(--text-primary)] wrap-anywhere">{a.name}</span>
                {withCouncil(a.name, a.local_authority) !== a.name && ` · ${a.local_authority}`}
              </p>
              {a.misses.map(({ measure, value }) => {
                const condition = filters.find((of) => of.measure === measure);
                const f = condition && heldTo(condition, a.code);
                return (
                  f && (
                    <p key={measure}>
                      {words.name(measure, f.label)}{" "}
                      <span className="font-medium tabular-nums text-[var(--text-primary)]">{words.figure(f, value, f, true)}</span>
                      {`${a.estimated?.includes(measure) ? ` ${tq("imputed")}` : ""} · ${words.missed(f, value)}`}
                    </p>
                  )
                );
              })}
            </div>
            <span className="ml-auto">
              <AreaActions code={a.code} name={a.name} saveAs={withCouncil(a.name, a.local_authority)} onOpen={() => openArea(a.code, {})} />
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
