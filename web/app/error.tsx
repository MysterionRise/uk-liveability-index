"use client";

import { PartFailure } from "@/components/PartFailure";

/** For what no closer boundary holds: the header, the search box, a page of text. */
export default function PageError({ error, retry }: { error: unknown; retry: () => void }) {
  return <PartFailure what="page" error={error} reset={retry} />;
}
