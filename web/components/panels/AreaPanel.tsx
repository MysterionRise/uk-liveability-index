"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { useData, useLiveability } from "@/components/AppData";
import { usePanel } from "@/components/PanelContext";
import { AreaProfileCard } from "@/components/genui/AreaProfileCard";
import { Button } from "@/components/ui";
import { ApiError, fetchProfile } from "@/lib/api";
import type { AreaProfile } from "@/lib/contracts.gen";

interface Loaded {
  key: string;
  profile?: AreaProfile;
  error?: string;
  /** The API's own "there is no such area" is the same the next time */
  final?: boolean;
}

/** The area selected on the map (or by the assistant), fetched for the current preset. */
export function AreaPanel() {
  const { state } = useLiveability();
  const { manifest } = useData();
  const { searched, setPart } = usePanel();
  const t = useTranslations("AreaPanel");
  const tf = useTranslations("Failure");
  const locale = useLocale();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  // How often "Try again" was pressed, and which press has had its answer
  const [asked, setAsked] = useState(0);
  const [answered, setAnswered] = useState(0);
  // The button goes with the message when a try succeeds, and whoever was on it was left on
  // nothing (as #372): the tab has the focus then
  const pressed = useRef(false);
  useEffect(() => {
    if (!pressed.current || !loaded?.profile) return;
    pressed.current = false;
    if (document.activeElement === document.body) document.getElementById("tab-area")?.focus();
  }, [loaded]);
  const code = state.map.selected;
  const weightsKey = JSON.stringify(state.theme_weights ?? {});
  const multipliersKey = JSON.stringify(state.indicator_weights ?? {});
  const found = searched?.code === code ? searched : null;
  // By the place that a neighbourhood was opened for, its card is the one the place has in the chat
  const place = state.map.selected_for?.code === code ? state.map.selected_for.place : undefined;
  const key = `${code}|${state.preset}|${locale}|${weightsKey}|${multipliersKey}|${place ?? ""}`;

  // The weights are the manifest's themes and measures once it is here, and the API refuses
  // any other
  const ready = manifest !== null;
  useEffect(() => {
    if (!code || !ready) return;
    let cancelled = false;
    const themeWeights = JSON.parse(weightsKey) as Record<string, number>;
    const indicatorWeights = JSON.parse(multipliersKey) as Record<string, number>;
    fetchProfile(code, state.preset, locale, themeWeights, indicatorWeights, place)
      .then((profile) => {
        if (cancelled) return;
        setLoaded({ key, profile });
        // The card of a neighbourhood is of all of it (#256)
        const whole = profile.level === "msoa" || profile.lsoa21cd === code;
        setPart(whole ? null : { of: code, code: profile.lsoa21cd });
      })
      .catch(
        (e) =>
          !cancelled &&
          setLoaded({ key, error: String(e.message ?? e), final: e instanceof ApiError && e.status >= 400 && e.status < 500 }),
      )
      .finally(() => !cancelled && setAnswered(asked));
    return () => {
      cancelled = true;
    };
  }, [ready, code, state.preset, key, locale, weightsKey, multipliersKey, place, asked, setPart]);

  if (!code) {
    // The search box outlines what it found; once something else is, this is no longer about it
    const [outlined = null, ...others] = state.map.highlighted;
    const chosen = searched && !others.length && searched.code === outlined ? searched.name : null;
    return (
      <p className="p-4 text-sm text-[var(--text-secondary)]">{chosen ? t("emptyFor", { name: chosen }) : t("empty")}</p>
    );
  }
  // Results for a previous selection are ignored until the new one arrives
  if (!loaded || loaded.key !== key)
    return (
      <p className="p-4 text-sm text-[var(--text-muted)]">{t("loading")}</p>
    );
  if (loaded.error)
    return (
      <div className="space-y-2 p-4 text-sm text-[var(--text-secondary)]">
        <p role="alert">{t("error", { error: loaded.error })}</p>
        {!loaded.final && (
          <Button busy={asked !== answered} onClick={() => {
              pressed.current = true;
              setAsked((n) => n + 1);
            }}
          >
            {tf(asked !== answered ? "retrying" : "retry")}
          </Button>
        )}
      </div>
    );
  return (
    <div className="p-2">
      <AreaProfileCard profile={loaded.profile!} opened={code} searched={found} />
    </div>
  );
}
