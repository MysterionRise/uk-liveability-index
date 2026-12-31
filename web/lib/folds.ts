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
 * that was stopped has no answer to make room for.
 */
export function foldedCalls(messages: Message[]): string[] {
  const folded: string[] = [];
  // Of the turn so far: its cards after the first that no words have come after yet
  let first = true;
  let waiting: string[] = [];
  const calls = new Map<string, string>();
  for (const message of messages) {
    if (message.role === "user") {
      first = true;
      waiting = [];
    } else if (message.role === "tool") {
      const card = isCardTool(calls.get(message.toolCallId) ?? "") && isResult(message) && String(message.content).trimStart().startsWith("{");
      if (!card) continue;
      if (!first) waiting.push(message.toolCallId);
      first = false;
    } else if (message.role === "assistant") {
      if (hasText(message) && !isClosing(message)) folded.push(...waiting.splice(0));
      for (const call of message.toolCalls ?? []) calls.set(call.id, call.function.name);
    }
  }
  return folded;
}
