"use client";

import { useTranslations } from "next-intl";
import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";

import { useData } from "@/components/AppData";
import { Button } from "@/components/ui";
import { askForShapesAgain, onShapesTrouble, shapesTrouble } from "@/lib/shapes";

/** The data, or some of the map's shapes, did not come: what still works, what to do about
 * it, and another try. Beside a map it lies over it, clear of the zoom buttons and under the
 * legend, the hover's text and the open credits. In a row of its own it took the map a third
 * of its height on a phone. The tile at the edge was no longer wanted then, so the message
 * went, the map grew, the tile was asked for again: that went round for good. Where the map
 * itself could not be drawn there is none to lie over, and its own message comes below. */
export function LoadFailure() {
  const { error } = useData();
  const shapes = useSyncExternalStore(onShapesTrouble, shapesTrouble, () => null);
  return error || shapes ? <Message shapes={shapes} /> : null;
}

function Message({ shapes }: { shapes: ReturnType<typeof shapesTrouble> }) {
  const { error, manifest, retrying, retry } = useData();
  const t = useTranslations("Failure");
  // The button goes when a try succeeds, also one that nobody asked for, and whoever was on it
  // was left on nothing (#372). Where the focus was is known only before the message is out of
  // the page, and the search box may come only after that. (Safari gives a pressed button no
  // focus)
  const pressed = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const leaves = useRef(false);
  useLayoutEffect(() => {
    const message = box.current;
    return () => {
      leaves.current = pressed.current || !!message?.contains(document.activeElement);
    };
  }, []);
  useEffect(
    () => () => {
      if (!leaves.current || document.activeElement !== document.body || !window.matchMedia("(pointer: fine)").matches) return;
      document.querySelector<HTMLElement>('[data-testid="search"] input')?.focus();
    },
    [],
  );
  const code = (chunks: React.ReactNode) => <code>{chunks}</code>;
  const busy = error ? retrying : !!shapes?.retrying;
  return (
    <div
      ref={box}
      className={`text-sm text-[var(--text-secondary)] ${
        manifest
          ? "absolute right-12 top-3 z-[5] w-[min(20rem,calc(100%-3.75rem))] flex flex-wrap items-baseline gap-x-3 gap-y-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-1)] px-3 py-2 shadow-sm has-[+[data-testid=failure-map]]:static has-[+[data-testid=failure-map]]:m-3"
          : "max-w-prose space-y-2 p-6"
      }`}
      role="alert"
      data-testid="load-failure"
    >
      <p className="w-full text-[var(--text-primary)]">{t(!manifest ? "noData" : error ? "noScores" : "noShapes")}</p>
      {/* The schema's own sentence names the versions and what to run (#326) */}
      {error?.reason === "schema" ? (
        <p>{error.message}</p>
      ) : (
        !manifest && <p>{t.rich(error?.reason === "replaced" ? "replaced" : "mayPass", { code })}</p>
      )}
      <Button
        busy={busy}
        onClick={() => {
          pressed.current = true;
          if (error) retry();
          askForShapesAgain();
        }}
      >
        {t(busy ? "retrying" : "retry")}
      </Button>
      {error?.reason !== "schema" && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("details")}</summary>
          <code>{error?.message ?? shapes?.message}</code>
        </details>
      )}
    </div>
  );
}
