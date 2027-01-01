/** Small shared pieces: cards, score bars in their theme's colour, bands and number formatting. */
import { useLocale, useTranslations } from "next-intl";
import { type ComponentProps, type ReactNode, createContext, useContext, useId } from "react";

import { bandVar } from "@/lib/colors";
import { useCoverageOf } from "@/lib/copy";
import { classOf, formatValue, pctRank, unitCode, unitSuffix } from "@/lib/format";
import { useLabels } from "@/lib/labels";
import { themeVar } from "@/lib/palette";
import { bandOf } from "@/lib/scoring";

export { formatValue } from "@/lib/format";

/** Beside what can be folded: it points at the words, or down at what they have opened. */
export function Chevron({ open }: { open: boolean }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden className={`h-5 w-4 shrink-0 text-[var(--text-secondary)] ${open ? "rotate-90" : ""}`}>
      <path d="m6 3.5 4.5 4.5L6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** How a card of the chat that can be folded to a line stands (Foldable). There is none around
 * the page's other cards, nor around a reply's first. */
export const FoldCtx = createContext<{ open: boolean; turn: () => void } | null>(null);

export function Card({ title, subtitle, inLine = subtitle, actions, children, testId }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  /** What stands beside the title of a folded card, where that is not the subtitle */
  inLine?: ReactNode;
  /** Buttons at the right end of the title's row */
  actions?: ReactNode;
  children: ReactNode;
  testId?: string;
}) {
  const fold = useContext(FoldCtx);
  const content = useId();
  const folded = fold?.open === false;
  const heading = title && (
    <h3 className="min-w-0 flex-1 text-[15px] font-semibold leading-snug">
      {fold ? (
        <button
          type="button"
          aria-expanded={fold.open}
          aria-controls={content}
          onClick={fold.turn}
          className={`flex w-full gap-2 text-left ${folded ? "min-h-11 items-center px-3" : "items-start"}`}
        >
          <span className={`min-w-0 flex-1 ${folded ? "truncate" : ""}`}>
            {title}
            {folded && inLine && <span className="text-xs font-normal text-[var(--text-secondary)]"> · {inLine}</span>}
          </span>
          <Chevron open={!folded} />
        </button>
      ) : (
        title
      )}
    </h3>
  );
  return (
    <section
      data-testid={testId}
      className={`rounded-xl border border-[var(--border)] bg-[var(--surface-1)] text-sm text-[var(--text-primary)] ${folded ? "my-1" : "my-2 p-3"}`}
    >
      {actions ? (
        <div className="flex items-start gap-2">
          {heading}
          {!folded && <div className="flex shrink-0 gap-1">{actions}</div>}
        </div>
      ) : (
        heading
      )}
      {!folded && subtitle && <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{subtitle}</p>}
      {/* A folded card keeps what was opened in it, and a ranking its places on the map */}
      <div id={content} hidden={folded} className={title ? "mt-2" : ""}>
        {children}
      </div>
    </section>
  );
}

/** A button that can be out of use and keep the focus. With `disabled` the browser takes the
 * focus from the button that was just pressed and gives it to nothing: the next Tab started
 * from the top of the page, or left it (#372). A control never takes itself from under the
 * focus: this one stays, says that it is out of use, and ignores the press. One that has to
 * go with what it acts on hands the focus to its neighbour first (ShortlistPanel). */
export function Button({ inactive, busy, onClick, className = "btn", ...rest }: ComponentProps<"button"> & {
  inactive?: boolean;
  /** Its work is under way */
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      className={className}
      aria-disabled={inactive || busy || undefined}
      aria-busy={busy || undefined}
      onClick={inactive || busy ? undefined : onClick}
      {...rest}
    />
  );
}

/** A 0–100 score as a thin bar with its value in text (the bar never carries it alone). */
export interface BarMark {
  value: number | null | undefined;
  kind: "local" | "england";
  label: string;
}

/** The columns of a bar with two figures, and of the line that heads them */
export const TWO_FIGURES = "grid grid-cols-[minmax(0,9.5rem)_minmax(3.5rem,1fr)_2.5rem_2.5rem] items-center gap-2";

export function ScoreBar({
  label,
  score,
  hint,
  marks = [],
  theme,
  whole,
}: {
  label: string;
  score: number | null | undefined;
  hint?: string;
  marks?: BarMark[];
  /** The figure of the larger area that this one is a part of, beside its own (null: it has none) */
  whole?: number | null;
  /** Theme id: the bar takes that theme's colour (ink when absent, e.g. an overall score) */
  theme?: string;
}) {
  const v = score == null || Number.isNaN(score) ? null : Math.max(0, Math.min(100, score));
  const shown = marks.filter((m) => m.value != null && !Number.isNaN(m.value));
  return (
    <div
      className={`${whole === undefined ? "grid grid-cols-[minmax(0,9.5rem)_1fr_2.5rem] items-center gap-2" : TWO_FIGURES} py-0.5`}
      title={[hint, ...shown.map((m) => `${m.label}: ${Math.round(m.value as number)}`)].filter(Boolean).join(" · ")}
    >
      {/* Beside two figures there is less room: a name goes on in a second line */}
      <span className={`${whole === undefined ? "truncate" : ""} text-xs text-[var(--text-secondary)]`} title={label}>{label}</span>
      <span className="relative h-2 rounded-r-[4px] bg-[var(--track)]">
        {v !== null && <span className="block h-2 rounded-r-[4px]" style={{ width: `${v}%`, background: themeVar(theme) }} />}
        {shown.map((m) => (
          <span
            key={m.kind}
            aria-hidden
            className={`absolute -top-0.5 h-3 ${m.kind === "local" ? "w-[2px] bg-[var(--text-primary)]" : "w-px bg-[var(--text-muted)]"}`}
            style={{ left: `calc(${Math.max(0, Math.min(100, m.value as number))}% - 1px)` }}
          />
        ))}
      </span>
      <span className="text-right text-xs tabular-nums text-[var(--text-primary)]">{v === null ? "–" : Math.round(v)}</span>
      {whole !== undefined && (
        <span className="text-right text-xs tabular-nums text-[var(--text-secondary)]">{whole === null ? "–" : Math.round(whole)}</span>
      )}
    </div>
  );
}

/** The fifth a percentile falls in, as a word and five boxes, beside the percentile itself.
 * The fifth is worked out here: the API's `band` is for one base, and the percentile shown
 * follows "Compare against" (#359). */
export function Band({ percentile, nationOf, urbanRural }: { percentile?: number | null; nationOf?: string; urbanRural?: boolean }) {
  const t = useTranslations("Band");
  const coverageOf = useCoverageOf();
  if (percentile == null) return null;
  const band = bandOf(percentile);
  return (
    <span data-testid="band" className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] px-2 py-0.5 text-xs text-[var(--text-secondary)]">
      <span className="flex gap-0.5" aria-hidden>
        {[1, 2, 3, 4, 5].map((b) => (
          <span
            key={b}
            className="h-2 w-1.5 rounded-[1px] border border-[var(--border)]"
            style={{ background: b <= band ? bandVar(band) : "var(--track)" }}
          />
        ))}
      </span>
      {t(String(band) as "1" | "2" | "3" | "4" | "5")}
      {` · ${
        urbanRural
          ? t("betterThanUrbanRural", { pct: pctRank(percentile) })
          : nationOf
            ? t("betterThanNation", { pct: pctRank(percentile), nationOf })
            : t("betterThan", { pct: pctRank(percentile), of: coverageOf })
      }`}
    </span>
  );
}

const QUALITY_KEYS = ["imputed", "low_n", "broadcast_msoa", "broadcast_lad", "not_available", "missing", "capped"] as const;

/** A short note for a value that isn't measured directly for the LSOA ("estimated"). */
export function useQualityNote(): (quality: string | null | undefined) => string | undefined {
  const t = useTranslations("Quality");
  return (quality) =>
    quality && (QUALITY_KEYS as readonly string[]).includes(quality) && quality !== "missing"
      ? t(quality as (typeof QUALITY_KEYS)[number])
      : undefined;
}

/** Under a figure that is an estimate and no count: the crime of all Greater Manchester (#598). */
export function EstimateMark() {
  const t = useTranslations("Quality");
  return <span className="block text-[10px] font-normal text-[var(--text-muted)]">{t("imputed")}</span>;
}

export function Muted({ children }: { children: ReactNode }) {
  return <p className="mt-2 text-xs text-[var(--text-muted)]">{children}</p>;
}

export function parseResult<T>(result: unknown): T | null {
  if (result == null) return null;
  if (typeof result !== "string") return result as T;
  try {
    return JSON.parse(result) as T;
  } catch {
    return null;
  }
}

/** A raw value with its unit in the interface language ("1,419 hours a year", "16.6 µg/m³");
 * `more`: decimals beyond the usual. `small`: the unit is small print, beside a large figure. */
export function ValueWithUnit({ value, id, unit, more, small }: { value: number | null | undefined; id: string; unit: string; more?: number; small?: boolean }) {
  const locale = useLocale();
  const labels = useLabels();
  const classes = useTranslations("Classes");
  const code = unitCode(unit);
  // The space before it is in the text: a margin is nothing to a screen reader, or in a copy
  const muted = `text-[var(--text-muted)] ${small ? "text-xs font-normal" : ""}`;
  if ((code === "class4" || code === "class5") && value != null && !Number.isNaN(value)) {
    // "Good (3.4)": the class the homes' mean rounds to, with the mean beside it
    return (
      <>
        {classes(`${code}.${classOf(value, code)}` as "class4.1")}{" "}
        <span className={muted}>({formatValue(value, unit, locale, more)})</span>
      </>
    );
  }
  const suffix = value == null ? "" : unitSuffix(unit, labels.unit(id));
  return (
    <>
      {formatValue(value, unit, locale, more)}
      {suffix && <> <span className={muted}>{suffix}</span></>}
    </>
  );
}
