"use client";

import { useTranslations } from "next-intl";
import { type ErrorInfo, catchError } from "next/error";

import { Button } from "@/components/ui";

interface Part {
  /** Which part of the page this is */
  what: "panel" | "map" | "page";
  /** A selector of what takes the focus when "Try again" goes with the message (#372) */
  neighbour?: string;
}

/** What stands in place of a part of the page that could not be drawn. */
export function PartFailure({ what, neighbour, error, reset }: Part & Pick<ErrorInfo, "error" | "reset">) {
  const t = useTranslations("Failure");
  return (
    <div className="space-y-2 p-4 text-sm text-[var(--text-primary)]" role="alert" data-testid={`failure-${what}`}>
      <p>{t(what)}</p>
      <Button
        onClick={() => {
          // A part of the program that did not arrive is not asked for twice by one page
          if (error instanceof Error && error.name === "ChunkLoadError") return window.location.reload();
          if (neighbour && window.matchMedia("(pointer: fine)").matches) document.querySelector<HTMLElement>(neighbour)?.focus();
          reset();
        }}
      >
        {t("retry")}
      </Button>
      <details className="text-xs text-[var(--text-secondary)]">
        <summary className="cursor-pointer">{t("details")}</summary>
        <code>{error instanceof Error ? error.message : String(error)}</code>
      </details>
    </div>
  );
}

/** Holds a part of the page: when it cannot be drawn, it says so in its own place and the
 * rest works on. One card or panel used to take the whole page with it (#383). */
export const PartBoundary = catchError(function Failed(part: Part, { error, reset }: ErrorInfo) {
  return <PartFailure {...part} error={error} reset={reset} />;
});
