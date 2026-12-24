import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { gradientCss } from "@/lib/colors";
import { type LayerReading, legendEnds } from "@/lib/layerWording";

/**
 * The diverging ramp as it appears on the map: worse than typical ← typical → better, or
 * for a measure that is not scored the lower and the higher figures (#335).
 * On a phone the legend starts folded to its title, since with the header it would take
 * most of the map (#188); a tap opens it, and a wider screen always shows it.
 */
/** Whether the viewport is a phone's (Tailwind's sm breakpoint); false on the server. */
function usePhone(): boolean {
  const [phone, setPhone] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(max-width: 639px)");
    const update = () => setPhone(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return phone;
}

export function MapLegend({
  label,
  against,
  tier,
  reading,
  dark,
  basemapMissing,
}: {
  label: string;
  against: string;
  /** The areas in view, and what their figures are */
  tier: string;
  reading: LayerReading;
  dark: boolean;
  basemapMissing: boolean;
}) {
  const [left, right] = legendEnds(reading);
  const t = useTranslations("Legend");
  const [open, setOpen] = useState(false);
  const phone = usePhone();
  return (
    <div
      className="absolute bottom-20 left-3 z-10 max-h-[calc(100cqh-5.5rem)] w-56 overflow-y-auto rounded-lg border sm:bottom-8 sm:max-h-[calc(100cqh-2.5rem)] sm:w-[17rem] border-[var(--border)] bg-[var(--surface-1)] p-3 text-xs shadow-sm"
      data-testid="legend"
    >
      {/* The fold is a phone thing: on a wider screen the title is plain text, so no
          button announces a fold that is not there (and the label is in the page once) */}
      {phone ? (
        <button
          type="button"
          className="flex w-full items-center justify-between text-left font-medium text-[var(--text-primary)]"
          aria-expanded={open}
          aria-controls="legend-body"
          onClick={() => setOpen((v) => !v)}
          data-testid="legend-toggle"
        >
          <span>{label}</span>
          <span aria-hidden="true" className="ml-2 text-[var(--text-muted)]">
            {open ? "–" : "+"}
          </span>
        </button>
      ) : (
        <div className="font-medium text-[var(--text-primary)]">{label}</div>
      )}
      <div id="legend-body" className={open ? "block" : "hidden sm:block"} data-testid="legend-body">
      <div className="text-[var(--text-muted)]" data-testid="legend-against">{against}</div>
      <div className="mb-2 text-[var(--text-muted)]" data-testid="legend-tier">{tier}</div>
      <div className="h-2.5 rounded-sm" style={{ background: gradientCss(dark) }} />
      <div className="mt-1 grid grid-cols-3 text-[var(--text-secondary)]">
        <span>{t(left.word)}</span>
        <span className="text-center">{t("typical")}</span>
        <span className="text-right">{t(right.word)}</span>
      </div>
      <div className="grid grid-cols-3 tabular-nums text-[var(--text-muted)]">
        <span>{left.percentile}</span>
        <span className="text-center">50</span>
        <span className="text-right">{right.percentile}</span>
      </div>
      <div className="mt-2 flex items-center gap-1.5 text-[var(--text-muted)]">
        <span className="inline-block h-2.5 w-2.5 rounded-sm bg-[var(--no-data)]" /> {t("noData")}
      </div>
      </div>
      {/* Outside the fold: on a phone it would be a map of nothing but colours, unexplained */}
      {basemapMissing && (
        <div className="mt-2 text-[var(--text-secondary)]" role="status">
          {t("noBasemap")}
        </div>
      )}
    </div>
  );
}
