/** Requests for the map's shapes that do not give up (#367). */
import { PAUSES, persist } from "@/lib/data";

/** What there is to say: some shapes did not come, or are being asked for again. */
export interface ShapesTrouble {
  retrying: boolean;
  message: string;
}

// The requests that have used up their tries: what went wrong last, and what sends those on
// that wait for the visitor
const failed = new Map<object, { message: string; again: (() => void) | null }>();
let trouble: ShapesTrouble | null = null;
// Between two tries that nobody asked for (ms)
const QUIET = 60_000;
const listeners = new Set<() => void>();

function tell() {
  const all = [...failed.values()];
  trouble = all.length ? { retrying: all.every(({ again }) => !again), message: all[0].message } : null;
  listeners.forEach((hear) => hear());
}

export const shapesTrouble = () => trouble;

export function onShapesTrouble(hear: () => void) {
  listeners.add(hear);
  return () => void listeners.delete(hear);
}

export function askForShapesAgain() {
  for (const one of failed.values()) {
    one.again?.();
    one.again = null;
  }
  tell();
}

/**
 * Asks until the answer comes, with the pauses of the scores file. After the last of them the
 * request waits until the visitor asks for another try, and is made once a minute without a
 * word, or the message would outlive the trouble. The map can let go of it, because it has
 * moved on or is gone. MapLibre does not ask for a tile again that has failed, so it is
 * not told: to it this is a request that takes long.
 */
export function untilItComes<T>(ask: () => Promise<T>, signal: AbortSignal): Promise<T> {
  const me = {};
  const forget = () => {
    if (failed.delete(me)) tell();
  };
  const work = async () => {
    for (;;) {
      try {
        return await persist(ask, PAUSES, signal);
      } catch (e) {
        if (signal.aborted) throw e;
        const pressed = new Promise<true>((go) => {
          failed.set(me, { message: String((e as Error)?.message ?? e), again: () => go(true) });
          tell();
        });
        while (!(await Promise.race([pressed, new Promise<false>((go) => setTimeout(go, QUIET, false))]))) {
          if (signal.aborted) throw e;
          try {
            return await ask();
          } catch {
            // As before
          }
        }
      }
    }
  };
  return new Promise<T>((come, stop) => {
    // At once, also in a pause between two tries: the message would stand until its end
    signal.addEventListener("abort", () => (forget(), stop(signal.reason)), { once: true });
    work().finally(forget).then(come, stop);
  });
}
