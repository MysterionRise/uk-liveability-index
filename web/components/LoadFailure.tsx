"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef } from "react";

import { useData } from "@/components/AppData";
import { Button } from "@/components/ui";

/** The data did not come: what still works, what to do about it, and another try. */
export function LoadFailure() {
  const { error, manifest, retrying, retry } = useData();
  const t = useTranslations("Failure");
  // The button goes when a try succeeds, and whoever pressed it was left on nothing (#372)
  const pressed = useRef(false);
  useEffect(
    () => () => {
      if (!pressed.current || document.activeElement !== document.body || !window.matchMedia("(pointer: fine)").matches) return;
      document.querySelector<HTMLElement>('[data-testid="search"] input')?.focus();
    },
    [],
  );
  if (!error) return null;
  const code = (chunks: React.ReactNode) => <code>{chunks}</code>;
  return (
    <div
      className={`space-y-2 text-sm text-[var(--text-secondary)] ${
        manifest ? "border-b border-[var(--border)] bg-[var(--surface-1)] px-3 py-2" : "max-w-prose p-6"
      }`}
      role="alert"
      data-testid="load-failure"
    >
      <p className="text-[var(--text-primary)]">{t(manifest ? "noScores" : "noData")}</p>
      {/* The schema's own sentence names the versions and what to run (#326) */}
      {error.reason === "schema" ? <p>{error.message}</p> : !manifest && <p>{t.rich(error.reason === "replaced" ? "replaced" : "mayPass", { code })}</p>}
      <Button
        busy={retrying}
        onClick={() => {
          pressed.current = true;
          retry();
        }}
      >
        {t(retrying ? "retrying" : "retry")}
      </Button>
      {error.reason !== "schema" && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("details")}</summary>
          <code>{error.message}</code>
        </details>
      )}
    </div>
  );
}
