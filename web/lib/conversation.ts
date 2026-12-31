/** What a conversation comes to when a run ends without an answer (#295). */
import type { Message } from "@ag-ui/client";

/** Whether a message is the result of a tool. When a run ends in the middle of a call,
 * CopilotKit's runtime may close the call with a result of its own. */
export const isResult = (message: Message): boolean =>
  message.role === "tool" &&
  !/"reason":\s*"(stop_requested|missing_terminal_event)"/.test(typeof message.content === "string" ? message.content : "");

export const hasText = (message: Message): boolean =>
  message.role === "assistant" && typeof message.content === "string" && message.content.trim() !== "";

/** Whether these are the words that `closeTurn` puts at the end of a turn. */
export const isClosing = ({ id }: Message): boolean => id.endsWith("-closed");

/** Whether the newest question has neither words nor a result after it. */
export function isUnanswered(messages: Message[]): boolean {
  const asked = messages.findLastIndex(({ role }) => role === "user");
  return asked >= 0 && !messages.slice(asked + 1).some((m) => isResult(m) || hasText(m));
}

/**
 * The messages with the turn of the question `id`, the last one, closed by a few words of the
 * assistant's. The whole conversation goes with every question, and a model that found two
 * questions without an answer gave both: the one that was stopped cost its answer after all,
 * and its tools changed the page. Calls that got no result go, for the same reason. By the id of
 * the words the API knows such a turn from an answer, in every language, and tells the model
 * that the question is withdrawn (`FriendlyAGUIAdapter`).
 */
export function closeTurn(messages: Message[], id: string, words: string): Message[] {
  const asked = messages.findIndex((m) => m.id === id);
  // A new conversation has begun since
  if (asked < 0) return messages;
  const turn = messages.slice(asked + 1);
  const done = new Set(turn.filter(isResult).map((m) => (m.role === "tool" ? m.toolCallId : "")));
  const kept = turn.flatMap((m): Message[] => {
    if (m.role === "tool") return done.has(m.toolCallId) ? [m] : [];
    if (m.role !== "assistant" || !m.toolCalls?.length) return [m];
    const toolCalls = m.toolCalls.filter((call) => done.has(call.id));
    if (toolCalls.length) return [{ ...m, toolCalls }];
    return hasText(m) ? [{ ...m, toolCalls: undefined }] : [];
  });
  return [...messages.slice(0, asked + 1), ...kept, { id: `${id}-closed`, role: "assistant", content: words }];
}
