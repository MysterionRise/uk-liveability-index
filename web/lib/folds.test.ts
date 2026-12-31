import type { Message } from "@ag-ui/client";
import { describe, expect, it } from "vitest";

import { closeTurn } from "./conversation";
import { foldedCalls, foldsOf } from "./folds";

const asks = (id: string): Message => ({ id, role: "user", content: "And there?" });
const says = (id: string, content: string): Message => ({ id, role: "assistant", content });
/** A call of a tool and its result */
const call = (id: string, name: string, result = "{}", content?: string): Message[] => [
  { id: `m-${id}`, role: "assistant", content, toolCalls: [{ id, type: "function", function: { name, arguments: "{}" } }] },
  { id: `r-${id}`, role: "tool", toolCallId: id, content: result },
];
const three = [...call("a", "get_area_profile"), ...call("b", "nearest_pois"), ...call("c", "compare_areas")];

describe("the cards of a reply that are a line each", () => {
  it("are those after its first, once its words have come", () => {
    expect(foldedCalls([asks("q"), ...three])).toEqual([]);
    expect(foldedCalls([asks("q"), ...three, says("s", " \n")])).toEqual([]);
    expect(foldedCalls([asks("q"), ...three, says("s", "Ten")])).toEqual(["b", "c"]);
  });

  it("are counted anew in every turn, and stay while the next is answered", () => {
    const before = [asks("q"), ...three, says("s", "Tenby.")];
    expect(foldedCalls([...before, asks("q2"), ...call("d", "rank_areas"), ...call("e", "rank_areas")])).toEqual(["b", "c"]);
    expect(foldedCalls([...before, asks("q2"), ...call("d", "rank_areas"), ...call("e", "rank_areas"), says("s2", "Leeds.")])).toEqual(["b", "c", "e"]);
  });

  it("are after the first as it stands in the reply, whichever result came first", () => {
    // Asked for in one message, as a model does: the cards stand in the order of the calls
    const together: Message = {
      id: "m", role: "assistant",
      toolCalls: ["a", "b", "c"].map((id) => ({ id, type: "function", function: { name: "nearest_pois", arguments: "{}" } })),
    };
    const result = (id: string, content = "{}"): Message => ({ id: `r-${id}`, role: "tool", toolCallId: id, content });
    const turn = [asks("q"), together, result("c"), result("b"), result("a"), says("s", "Tenby.")];
    expect(foldedCalls(turn)).toEqual(["b", "c"]);
    // The first of those that are a card
    expect(foldedCalls([asks("q"), together, result("c"), result("b"), result("a", "No such place."), says("s", "Tenby.")])).toEqual(["c"]);
  });

  it("have the words after them, not before or beside them", () => {
    expect(foldedCalls([asks("q"), ...call("a", "rank_areas"), ...call("b", "nearest_pois", "{}", "Let me look.")])).toEqual([]);
    expect(foldedCalls([asks("q"), ...call("a", "rank_areas"), ...call("b", "nearest_pois"), says("s", "Leeds."), ...call("c", "nearest_pois")])).toEqual(["b"]);
  });

  it("do not begin with a chip, a call that failed or one that was cut off", () => {
    const none = [
      ...call("s", "search_place", "[]"),
      ...call("w", "set_weights", '{"preset": "family"}'),
      ...call("x", "rank_areas", "No place is called that.\n\nFix the errors and try again."),
      ...call("y", "nearest_pois", '{"status": "error", "reason": "missing_terminal_event"}'),
    ];
    expect(foldedCalls([asks("q"), ...none, ...three, says("s", "Tenby.")])).toEqual(["b", "c"]);
  });

  it("are none in a turn that was stopped", () => {
    expect(foldedCalls(closeTurn([asks("q"), ...three], "q", "Stopped."))).toEqual([]);
  });
});

describe("the cards of a reply that is being read", () => {
  it("stay as they are until the next question", () => {
    let messages: Message[] = [asks("q"), ...three];
    const folds = foldsOf(() => messages);
    folds.hold();
    messages = [...messages, says("s", "Tenby.")];
    expect(folds.now()).toEqual([]);
    messages = [...messages, asks("q2"), ...call("d", "rank_areas"), ...call("e", "rank_areas")];
    expect(folds.now()).toEqual(["b", "c"]);
    // Nothing holds this one
    messages = [...messages, says("s2", "Leeds.")];
    expect(folds.now()).toEqual(["b", "c", "e"]);
  });

  it("do not open again where they are a line already", () => {
    let messages: Message[] = [asks("q"), ...three, says("s", "Tenby.")];
    const folds = foldsOf(() => messages);
    folds.hold();
    messages = [...messages, ...call("d", "nearest_pois"), says("s2", "And Saundersfoot.")];
    expect(folds.now()).toEqual(["b", "c"]);
    folds.hold();
    expect(folds.now()).toEqual(["b", "c"]);
  });
});
