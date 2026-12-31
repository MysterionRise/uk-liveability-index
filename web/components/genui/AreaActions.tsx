"use client";

import { useTranslations } from "next-intl";

import { useLiveability } from "@/components/AppData";
import { usePanel } from "@/components/PanelContext";
import { Icon } from "@/components/genui/AreaProfileCard";
import { boxOf } from "@/lib/areas";
import type { Point } from "@/lib/contracts.gen";
import type { LiveabilityState } from "@/lib/state";

/** Opens the card of an area of any tier by the area's own code: a neighbourhood stays one in
 * the address, in the shortlist and for the assistant, though its card shows one small area of
 * it (#405). What was pressed goes out of sight with its tab, so the focus goes to the card's
 * (as #372). */
export function useOpenArea(): (code: string, map: Partial<LiveabilityState["map"]>) => void {
  const { update } = useLiveability();
  const { setTab } = usePanel();
  return (code, map) => {
    update((s) => ({ ...s, map: { ...s.map, ...map, selected: code } }));
    // Of an area that only misses a list there is no more than its code: the map follows once it
    // is known where that is, unless another area has been opened by then
    if (!map.bbox) {
      void boxOf(code).catch(() => null).then((bbox) =>
        update((s) => (bbox && s.map.selected === code ? { ...s, map: { ...s.map, bbox } } : s)),
      );
    }
    setTab("area");
    if (document.activeElement?.closest('[role="tabpanel"]')) document.getElementById("tab-area")?.focus();
  };
}

function Chip({ children }: { children: React.ReactNode }) {
  return <span className="btn flex items-center gap-1 whitespace-nowrap !px-2 !py-0.5">{children}</span>;
}

/** What is seen of the two buttons. */
function useChips(saved: boolean, compact?: boolean) {
  const t = useTranslations("Actions");
  return {
    open: <Chip>{t("open")}</Chip>,
    save: (
      <Chip>
        <Icon of="star" filled={saved} />
        <span className={compact ? "max-sm:sr-only" : ""}>{t(saved ? "saved" : "save")}</span>
      </Chip>
    ),
  };
}

// 44 px to a finger, whatever the chip in it measures
const BUTTON = "grid min-h-6 place-items-center rounded-lg pointer-coarse:min-h-11 pointer-coarse:min-w-11";
const ROW = "flex shrink-0 items-center justify-end gap-1 pointer-coarse:gap-0.5";

/** The room of the two buttons at their widest, for the words beside them. */
export function AreaActionsRoom({ compact }: { compact?: boolean }) {
  const chips = useChips(true, compact);
  return (
    <span aria-hidden className={`${ROW} invisible`}>
      <span className={BUTTON}>{chips.open}</span>
      <span className={BUTTON}>{chips.save}</span>
    </span>
  );
}

/** "Open" and "Save" beside an area of a list. */
export function AreaActions({
  code,
  name,
  saveAs,
  centre,
  onOpen,
  compact,
}: {
  code: string;
  name: string;
  /** The name it has in the shortlist */
  saveAs: string;
  centre?: Point | null;
  onOpen: () => void;
  /** Where there is little room, the star alone stands for "Save" */
  compact?: boolean;
}) {
  const { state, update } = useLiveability();
  const t = useTranslations("Actions");
  const saved = state.shortlist.some((i) => i.code === code);
  const chips = useChips(saved, compact);
  return (
    <span className={ROW} data-testid="area-actions">
      <button type="button" className={BUTTON} aria-label={t("openNamed", { name })} onClick={onOpen}>
        {chips.open}
      </button>
      {/* It takes the area out again too, so it never goes out of use under the focus */}
      <button
        type="button"
        className={BUTTON}
        aria-label={t(saved ? "savedNamed" : "saveNamed", { name })}
        onClick={() =>
          update((s) => ({
            ...s,
            shortlist: s.shortlist.some((i) => i.code === code)
              ? s.shortlist.filter((i) => i.code !== code)
              : [...s.shortlist, { code, name: saveAs, centre: centre ?? null }],
          }))
        }
      >
        {chips.save}
      </button>
    </span>
  );
}
