"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { useData, useLiveability, useScores } from "@/components/AppData";
import { usePanel } from "@/components/PanelContext";
import { meanOverall } from "@/lib/areas";
import { type SqlData, SqlResult } from "@/components/genui/SqlResult";
import { CorrelationHeatmap } from "@/components/panels/CorrelationHeatmap";
import { IndicatorHistogram } from "@/components/panels/IndicatorHistogram";
import { Button } from "@/components/ui";
import { runSql } from "@/lib/api";

const EXAMPLE = `SELECT lad_nm, round(median(overall), 1) AS median_overall, count(*) AS lsoas
FROM lsoa
GROUP BY lad_nm
ORDER BY median_overall DESC
LIMIT 20`;

/** Analyst mode: the distribution of the current map layer and a read-only SQL console. */
export function AnalystPanel() {
  const { scores } = useData();
  const { state } = useLiveability();
  const { part } = usePanel();
  const t = useTranslations("Analyst");
  const values = useScores(state);
  const [query, setQuery] = useState(EXAMPLE);
  const [result, setResult] = useState<SqlData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Of a council that is open, the small area on its card
  const { selected } = state.map;
  const shown = part && part.of === selected ? part.code : selected;
  const selectedIndex = shown && scores ? scores.index.get(shown) : undefined;
  // A neighbourhood's figure is the average of its small areas, as on its card (#256)
  const inside = selectedIndex === undefined && values && scores ? scores.msoa.flatMap((code, i) => (code === shown ? [i] : [])) : [];
  const average = values && scores ? meanOverall(Float64Array.from(inside, (i) => values.score[i]), inside, scores) : null;

  return (
    <div className="space-y-3 p-3 text-sm" data-testid="analyst">
      {values && (
        <IndicatorHistogram
          values={values.score}
          label={values.label}
          theme={values.theme}
          marker={selectedIndex !== undefined ? values.score[selectedIndex] : average}
        />
      )}
      <CorrelationHeatmap />
      <div>
        <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]" htmlFor="sql">
          {t("sqlLabel")}
        </label>
        <textarea
          id="sql"
          className="input h-36 w-full font-mono text-xs"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          spellCheck={false}
        />
        <Button
          className="btn mt-1"
          busy={busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              setResult(await runSql(query));
            } catch (e) {
              setError(String((e as Error).message ?? e));
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? t("running") : t("run")}
        </Button>
        {error && <p className="mt-1 text-xs text-[var(--critical)]" role="alert">⚠ {error}</p>}
      </div>
      {result && <SqlResult data={result} />}
    </div>
  );
}
