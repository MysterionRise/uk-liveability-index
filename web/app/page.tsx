"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { useData, useLiveability } from "@/components/AppData";
import { LoadFailure } from "@/components/LoadFailure";
import { LocaleToggle } from "@/components/LocaleProvider";
import { useFoldedMap } from "@/components/MapFold";
import { Onboarding } from "@/components/Onboarding";
import { PartBoundary } from "@/components/PartFailure";
import { SearchBox } from "@/components/SearchBox";
import { SidePanel } from "@/components/SidePanel";
import { ThemeToggle } from "@/components/ThemeProvider";
import { useCoverageIn } from "@/lib/copy";

// MapLibre needs the browser
const LiveabilityMap = dynamic(() => import("@/components/map/LiveabilityMap").then((m) => m.LiveabilityMap), {
  ssr: false,
});

export default function Home() {
  const { error, manifest, scores } = useData();
  const { unread } = useLiveability();
  const t = useTranslations("Header");
  const coverageIn = useCoverageIn();
  const folded = useFoldedMap();
  const count = manifest?.lsoa_count ?? 0;
  // Without the manifest nothing here works: no measure to weigh, no area to name (#367)
  const nothing = error !== null && !manifest;
  return (
    <>
      {/* minmax(0, …) columns: content can't widen the page past a phone screen */}
      <main className="grid h-dvh grid-cols-[minmax(0,1fr)] grid-rows-[auto_1fr] bg-[var(--page)] text-[var(--text-primary)]">
        <header
          className={`flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-[var(--border)] bg-[var(--surface-1)] px-4 py-2 ${folded.header}`}
        >
          <h1 className={`text-base font-semibold ${folded.title}`}>{t("title")}</h1>
          {manifest && (
            <span className="hidden text-xs text-[var(--text-secondary)] lg:inline">
              {manifest.demo ? t("demoBlurb", { count }) : t("blurb", { count, coverageIn })}
            </span>
          )}
          {manifest?.demo && (
            <span
              className={`rounded border border-[var(--border)] px-1.5 py-0.5 text-xs text-[var(--text-secondary)] ${folded.title}`}
              data-testid="demo-badge"
              title={t("demoBadgeTitle")}
            >
              {t("demoBadge")}
            </span>
          )}
          <div className="order-last w-full sm:order-none sm:ml-auto sm:w-auto">
            {!nothing && <SearchBox />}
          </div>
          <nav className="ml-auto flex flex-wrap items-center gap-x-3 text-xs text-[var(--text-secondary)] sm:ml-0" aria-label={t("about")}>
            <Link className="underline" href="/methodology">
              {t("howScoresWork")}
            </Link>
            <Link className="underline" href="/about">
              {t("sources")}
            </Link>
            <LocaleToggle label={t("language")} />
            <ThemeToggle label={t("theme")} />
          </nav>
        </header>
        {nothing ? (
          <LoadFailure />
        ) : (
          // On a phone the map and the panel share the height evenly, until the panel has what it
          // asks for; then the map grows to 45%, and the panel has the rest
          <div
            className={`relative row-start-2 grid min-h-0 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,45dvh)_auto] md:grid-cols-[minmax(0,1fr)_minmax(360px,440px)] md:grid-rows-1 ${folded.parts}`}
          >
            <div id="map-column" className={`flex min-h-0 flex-col ${folded.map}`} data-testid="map-column">
              {/* There before its words are: a screen reader is told of a change */}
              <div role="status" data-testid="link-unread" className="text-sm">
                {unread && <p className="border-b border-[var(--border)] bg-[var(--surface-1)] px-3 py-2">{t("linkUnread")}</p>}
              </div>
              {/* What stands in place of the map can be higher than it, and lay over the tabs */}
              <div className="relative min-h-0 flex-1 has-[[data-testid=failure-map]]:overflow-y-auto">
                <LoadFailure />
                <PartBoundary what="map" neighbour='[data-testid="search"] input'>
                  <LiveabilityMap />
                </PartBoundary>
                {!scores && !error && (
                  <div
                    className="absolute inset-0 z-10 grid place-items-center bg-[var(--page)]/60 text-sm text-[var(--text-secondary)]"
                    role="status"
                    data-testid="map-loading"
                  >
                    {t("loading")}
                  </div>
                )}
                <Onboarding />
              </div>
            </div>
            <div className="min-h-28 md:min-h-0">
              <SidePanel />
            </div>
          </div>
        )}
      </main>
    </>
  );
}
