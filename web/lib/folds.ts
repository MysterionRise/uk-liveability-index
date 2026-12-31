/** Which cards of a conversation are a line each: a reply gives its cards before its words, and
 * three cards had put the sentence that answers three screens down (#407). */
import type { Message } from "@ag-ui/client";

import { hasText, isClosing, isResult } from "./conversation";

/** The tools whose result is a card. The others' are a line already. */
export const CARD_TOOLS = ["rank_areas", "get_area_profile", "compare_areas", "nearest_pois", "explain_score", "run_sql"] as const;
const isCardTool = (name: string) => (CARD_TOOLS as readonly string[]).includes(name);

/**
 * The calls whose cards fold: in every turn those after its first card, once the assistant has
 * said something after them. Words in the message that makes the call came before it. A call
 * that failed has no card (its result is a sentence for the model, not an object), and a turn
 * that was stopped has no answer to make room for. Cards stand in the order of their calls; of
 * calls made together the first is often the last to have its result.
 */
export function foldedCalls(messages: Message[]): string[] {
  const folded = new Set<string>();
  // Of the turn so far: its calls that can have a card, and those that have one
  let calls: string[] = [];
  const cards = new Set<string>();
  for (const message of messages) {
    if (message.role === "user") {
      calls = [];
    } else if (message.role === "tool") {
      if (isResult(message) && String(message.content).trimStart().startsWith("{")) cards.add(message.toolCallId);
    } else if (message.role === "assistant") {
      if (hasText(message) && !isClosing(message)) {
        for (const id of calls.filter((call) => cards.has(call)).slice(1)) folded.add(id);
      }
      for (const { id, function: { name } } of message.toolCalls ?? []) if (isCardTool(name)) calls.push(id);
    }
  }
  return [...folded];
}

/** `foldedCalls` as a conversation goes on. From `hold`, which says that the visitor is reading,
 * nothing folds until the next question: what folds over their place takes it from them. */
export function foldsOf(messages: () => Message[]) {
  let held: { question?: string; folded: string[] } | null = null;
  const question = () => messages().findLast(({ role }) => role === "user")?.id;
  const now = () => (held && held.question === question() ? held.folded : foldedCalls(messages()));
  const hold = () => {
    held = { question: question(), folded: now() };
  };
  return { now, hold };
}
