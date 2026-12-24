import type { Message } from "@ag-ui/client";
import { describe, expect, it } from "vitest";

import { closeTurn, isUnanswered } from "./conversation";

const user = (id: string): Message => ({ id, role: "user", content: `Question ${id}?` });
const says = (id: string, content: string): Message => ({ id, role: "assistant", content });
const calls = (id: string, ...ids: string[]): Message => ({
  id,
  role: "assistant",
  toolCalls: ids.map((call) => ({ id: call, type: "function", function: { name: "rank_areas", arguments: "{}" } })),
});
const result = (call: string, content = "{}"): Message => ({ id: `${call}-r`, role: "tool", toolCallId: call, content });
// How the runtime closes a call of a run that was stopped, and of one that was cut off
const stopped = '{"status":"stopped","reason":"stop_requested","message":"Run stopped by user"}';
const cut = '{"status":"error","reason":"missing_terminal_event","message":"Run ended without emitting a terminal event"}';

describe("a turn that was stopped", () => {
  const close = (...messages: Message[]) => closeTurn(messages, "q2", "Stopped.");
  const before = [user("q1"), says("a1", "Leeds.")];
  const closed = says("q2-closed", "Stopped.");

  it("is closed after the question that got nothing", () => {
    expect(close(...before, user("q2"))).toEqual([...before, user("q2"), closed]);
  });

  it("loses the calls without a result, also those that the runtime closed itself", () => {
    for (const rest of [[calls("c", "x")], [calls("c", "x"), result("x", stopped)], [calls("c", "x"), result("x", cut)]]) {
      expect(close(...before, user("q2"), ...rest)).toEqual([...before, user("q2"), closed]);
    }
  });

  it("keeps the words and the cards that had come", () => {
    const half = says("a2", "Headingley is");
    expect(close(user("q2"), half)).toEqual([user("q2"), half, closed]);
    expect(close(user("q2"), calls("c", "x", "y"), result("x"))).toEqual([user("q2"), calls("c", "x"), result("x"), closed]);
    expect(close(user("q2"), { ...calls("c", "x"), content: "I'll look." } as Message)).toMatchObject([user("q2"), { id: "c", content: "I'll look." }, closed]);
  });

  it("is nothing to a conversation that began again", () => {
    expect(close(user("q9"))).toEqual([user("q9")]);
  });
});

describe("a question without an answer", () => {
  it("has nothing after it, or calls that got no result", () => {
    expect(isUnanswered([user("q1")])).toBe(true);
    expect(isUnanswered([user("q1"), says("a1", "Leeds."), user("q2"), calls("c", "x"), says("a2", " ")])).toBe(true);
    expect(isUnanswered([user("q1"), calls("c", "x"), result("x", cut)])).toBe(true);
  });

  it("is not one with words or a card, nor an empty conversation", () => {
    expect(isUnanswered([])).toBe(false);
    expect(isUnanswered([user("q1"), says("a1", "Leeds.")])).toBe(false);
    expect(isUnanswered([user("q1"), calls("c", "x"), result("x")])).toBe(false);
    expect(isUnanswered(closeTurn([user("q1")], "q1", "Stopped."))).toBe(false);
  });
});
