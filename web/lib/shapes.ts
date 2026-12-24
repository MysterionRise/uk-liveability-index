/** Requests for the map's shapes that do not give up (#367). */
import { PAUSES, persist } from "@/lib/data";

/** What there is to say: some shapes did not come, or are being asked for again. */
export interface ShapesTrouble {
  retrying: boolean;
  message: string;
}

// The requests that have used up their tries, with what went wrong last, and those of them
// that wait for the visitor
const failed = new Map<object, string>();
let waiting: (() => void)[] = [];
let trouble: ShapesTrouble | null = null;
const listeners = new Set<() => void>();

function tell() {
  trouble = failed.size ? { retrying: !waiting.length, message: [...failed.values()][0] } : null;
  listeners.forEach((hear) => hear());
}

export const shapesTrouble = () => trouble;

export function onShapesTrouble(hear: () => void) {
  listeners.add(hear);
  return () => void listeners.delete(hear);
}

export function askForShapesAgain() {
  const all = waiting;
  waiting = [];
  tell();
  all.forEach((go) => go());
}

/**
 * Asks until the answer comes, with the pauses of the scores file. After the last of them the
 * request waits until the visitor asks for another try, or the map lets go of it because it
 * has moved on. MapLibre does not ask for a tile again that has failed, so it is not told: to
 * it this is a request that takes long.
 */
export async function untilItComes<T>(ask: () => Promise<T>, signal: AbortSignal): Promise<T> {
  const me = {};
  try {
    for (;;) {
      try {
        return await persist(ask, PAUSES, signal);
      } catch (e) {
        if (signal.aborted) throw e;
        failed.set(me, String((e as Error)?.message ?? e));
        await new Promise<void>((go, stop) => {
          waiting.push(go);
          signal.addEventListener(
            "abort",
            () => {
              waiting = waiting.filter((other) => other !== go);
              stop(signal.reason);
            },
            { once: true },
          );
          tell();
        });
      }
    }
  } finally {
    if (failed.delete(me)) tell();
  }
}
