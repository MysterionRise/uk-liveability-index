"use client";

import { useLocale, useTranslations } from "next-intl";
import { useRef } from "react";
import { headlineWithin } from "@/lib/data";

import { useData, useLiveability } from "@/components/AppData";
import { ProfileBox } from "@/components/ProfileBox";
import { Button, formatValue } from "@/components/ui";
import { useLabels } from "@/lib/labels";
import { layerReading } from "@/lib/layerWording";
import { unitSuffix } from "@/lib/format";
import { themeVar } from "@/lib/palette";
import { PROFILE_OPTION, cleanProfile, isTweaked, profileState, saveProfile, savedFromState, useSavedProfile } from "@/lib/profileStore";
import { type CompareWithin, effectiveWeights } from "@/lib/state";

/** A sentence about yourself or a preset to start from, then one slider per theme.
 * Moving a slider recolours the map at once, and the assistant sees the new weights on
 * its next turn. */
export function WeightPanel() {
  const { manifest } = useData();
  const { state, update, link, leaveLink } = useLiveability();
  const t = useTranslations("Weights");
  const tn = useTranslations("Nations");
  const tr = useTranslations("Ranked");
  const ts = useTranslations("Shortlist");
  const locale = useLocale();
  // Nations whose headline compares within themselves (headline_within, #147)
  const ownNations = Object.entries(headlineWithin(manifest))
    .filter(([code, rule]) => rule === "nation" && manifest?.geography?.active?.includes(code))
    .map(([code]) => code);
  const labels = useLabels();
  const stored = useSavedProfile();
  const picker = useRef<HTMLSelectElement>(null);
  if (!manifest) return null;
  // As far as this data pack goes: a weight it has no measure for is nothing to reset
  const saved = cleanProfile(stored, manifest);
  const weights = effectiveWeights(manifest, state).themes;
  const preset = manifest.presets[state.preset];
  const active = state.profile;
  // What the sliders started from: the profile a link brought, or the one kept here
  const base = link ?? saved;
  const tweaked = active ? (base ? isTweaked(base, state) : Object.keys(state.theme_weights).length > 0) : false;
  const canReset = active ? tweaked : Object.keys(state.theme_weights).length > 0;

  const reset = () =>
    update((s) =>
      s.profile && base
        ? { ...s, theme_weights: { ...base.theme_weights }, indicator_weights: { ...base.indicator_weights } }
        : { ...s, theme_weights: {} },
    );

  // What the assistant holds every list to, from the reader's own words
  const budget = (active?.conditions ?? []).map(({ measure, at_most }) => {
    const id = measure.slice("indicator:".length);
    const unit = manifest.indicators.find((i) => i.id === id)?.unit ?? "£";
    const suffix = unitSuffix(unit, labels.unit(id));
    const value = `${formatValue(at_most ?? null, unit, locale)}${suffix ? ` ${suffix}` : ""}`;
    return { measure, limit: tr("atMost", { label: labels.indicator(id), value }) };
  });
  // These buttons go with what they take away, so the focus goes to the limit that is left, or
  // to the choice of a profile (#625)
  const takeOff = (measure: string, line: Element | null) => {
    const other = [line?.nextElementSibling, line?.previousElementSibling].find((e) => e?.matches('[data-testid="budget"]'));
    (other?.querySelector("button") ?? picker.current)?.focus();
    update((s) =>
      s.profile ? { ...s, profile: { ...s.profile, conditions: s.profile.conditions?.filter((c) => c.measure !== measure) } } : s,
    );
  };
  const toPicker = (then: () => void) => () => {
    picker.current?.focus();
    then();
  };

  const applySaved = () => {
    if (!saved) return;
    leaveLink();
    update((s) => ({ ...s, ...profileState(saved) }));
  };
  const keepLinked = () => {
    saveProfile(savedFromState(state, link));
    leaveLink();
  };
  const clearProfile = () => {
    // Somebody else's profile is only put away: the reader's own stays saved
    if (!link) saveProfile(null);
    update((s) => ({ ...s, theme_weights: {}, indicator_weights: {}, profile: null }));
  };

  return (
    <div className="space-y-3 p-3 text-sm" data-testid="weights">
      <div>
        <span className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">{t("describeYourself")}</span>
        <ProfileBox />
      </div>

      <label className="block">
        <span className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">{t("startFromPreset")}</span>
        <select
          ref={picker}
          className="input w-full"
          value={active ? PROFILE_OPTION : state.preset}
          data-testid="preset-select"
          onChange={(e) => {
            const value = e.target.value;
            if (value === PROFILE_OPTION) {
              applySaved();
              return;
            }
            update((s) => ({ ...s, preset: value, theme_weights: {}, indicator_weights: {}, profile: null }));
          }}
        >
          {(active || saved) && (
            <option value={PROFILE_OPTION}>
              {link ? t("sharedProfile", { name: link.name }) : t("myProfile", { name: active?.name ?? saved?.name ?? "" })}
            </option>
          )}
          {Object.keys(manifest.presets).map((id) => (
            <option key={id} value={id}>{labels.preset(id)}</option>
          ))}
        </select>
        {active ? (
          <span className="mt-1 block text-xs text-[var(--text-muted)]" data-testid="profile-card">
            {/* A profile with no sentence of its own shows none: the preset's is about
                other weights */}
            {active.rationale || base?.rationale}
            {(base?.engine ?? "model") === "rules" && <> {t("profileByRules")}</>}{" "}
            {link && (
              <>
                <button className="underline" data-testid="profile-keep" onClick={toPicker(keepLinked)}>
                  {t("keepProfile")}
                </button>{" "}
              </>
            )}
            {link && saved ? (
              <button className="underline" data-testid="profile-back" onClick={toPicker(applySaved)}>
                {t("backToProfile", { name: saved.name })}
              </button>
            ) : (
              <button className="underline" data-testid="profile-clear" onClick={toPicker(clearProfile)}>
                {t("clearProfile")}
              </button>
            )}
          </span>
        ) : (
          preset && <span className="mt-1 block text-xs text-[var(--text-muted)]">{labels.presetDescription(state.preset)}</span>
        )}
      </label>

      {budget.map(({ measure, limit }, i) => (
        <p key={measure} className="text-xs text-[var(--text-secondary)]" data-testid="budget">
          {/* Who would buy or rent: one of the two is enough */}
          {i ? `${tr("or")} ${limit}` : t("budget", { limit })}{" "}
          <button className="underline" data-testid="budget-remove" aria-label={`${ts("remove")}: ${limit}`} onClick={(e) => takeOff(measure, e.currentTarget.closest("p"))}>
            {ts("remove")}
          </button>
        </p>
      ))}

      <div>
        <div className="mb-1 flex items-baseline justify-between">
          <span className="text-xs font-medium text-[var(--text-secondary)]">{t("howMuch")}</span>
          <Button
            className="text-xs underline aria-disabled:text-[var(--text-muted)] aria-disabled:no-underline"
            inactive={!canReset}
            data-testid="weights-reset"
            onClick={reset}
          >
            {t("reset")}
          </Button>
        </div>
        {Object.keys(manifest.themes).map((theme) => (
          <label key={theme} className="grid grid-cols-[8.5rem_1fr_2rem] items-center gap-2 py-1">
            <span className="flex min-w-0 items-center gap-1.5 text-xs" title={`${labels.theme(theme)}: ${labels.themeDescription(theme)}`}>
              <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: themeVar(theme) }} aria-hidden />
              <span className="truncate">{labels.theme(theme)}</span>
            </span>
            <input
              type="range"
              style={{ accentColor: themeVar(theme) }}
              min={0}
              max={3}
              step={0.25}
              value={weights[theme] ?? 0}
              aria-label={t("weightOf", { theme: labels.theme(theme) })}
              data-testid={`weight-${theme}`}
              onChange={(e) => {
                const v = Number(e.target.value);
                // With every other theme at 0 there would be nothing to score: the last
                // theme with weight stays at a quarter
                const others = Object.keys(manifest.themes).some((o) => o !== theme && (weights[o] ?? 0) > 0);
                update((s) => ({ ...s, theme_weights: { ...s.theme_weights, [theme]: v > 0 || others ? v : 0.25 } }));
              }}
            />
            <span className="text-right text-xs tabular-nums">{(weights[theme] ?? 0).toFixed(2).replace(/\.?0+$/, "")}</span>
          </label>
        ))}
      </div>

      <label className="block">
        <span className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">{t("colourBy")}</span>
        <select
          className="input w-full"
          value={state.map.layer}
          data-testid="layer-select"
          onChange={(e) => update((s) => ({ ...s, map: { ...s.map, layer: e.target.value } }))}
        >
          <option value="overall">{t("overall")}</option>
          <optgroup label={t("themes")}>
            {Object.keys(manifest.themes).map((id) => <option key={id} value={`theme:${id}`}>{labels.theme(id)}</option>)}
          </optgroup>
          <optgroup label={t("indicators")}>
            {manifest.indicators
              .filter((i) => manifest.scored_indicators.includes(i.id))
              .map((i) => <option key={i.id} value={`indicator:${i.id}`}>{labels.indicator(i.id)}</option>)}
          </optgroup>
          {(manifest.context_indicators?.length ?? 0) > 0 && (
            <optgroup label={t("contextIndicators")}>
              {manifest.indicators
                .filter((i) => manifest.context_indicators?.includes(i.id))
                .map((i) => <option key={i.id} value={`indicator:${i.id}`}>{labels.indicator(i.id)}</option>)}
            </optgroup>
          )}
        </select>
      </label>

      <label className="block text-xs">
        <span className="font-medium">{t("compareAgainst")}</span>
        <select
          className="input mt-1 w-full"
          data-testid="compare-within"
          value={state.compare_within}
          onChange={(e) => {
            const compare_within = e.target.value as CompareWithin;
            update((s) => ({
              ...s,
              compare_within,
              compare_within_urban_rural: compare_within === "urban_rural",
            }));
          }}
        >
          <option value="uk">{t("compare.uk")}</option>
          {(manifest.geography?.active ?? []).length > 1 && <option value="nation">{t("compare.nation")}</option>}
          <option value="urban_rural">{t("compare.urban_rural")}</option>
        </select>
        <span className="mt-1 block text-[var(--text-muted)]">
          {layerReading(manifest, state.map.layer).eachNation
            ? t("compareHint.own_nation")
            : state.compare_within === "uk" && ownNations.length
              ? t("compareHint.uk_own", { nations: ownNations.map((c) => tn(c as "E" | "W" | "S" | "N" | "I")).join(", ") })
              : t(`compareHint.${state.compare_within}`)}
        </span>
      </label>
    </div>
  );
}
