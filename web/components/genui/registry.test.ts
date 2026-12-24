import { NextIntlClientProvider } from "next-intl";
import { type ReactElement, createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { Answering } from "@/components/Conversation";
import en from "@/messages/en.json";

import { GenerativeUI } from "./registry";

interface Tool {
  name: string;
  render: (call: { status: string; result?: string; parameters: object; toolCallId?: string }) => ReactElement | null;
}
const tools = vi.hoisted(() => [] as Tool[]);
const agent = vi.hoisted(() => ({ messages: [] as object[] }));
vi.mock("@copilotkit/react-core/v2", () => ({
  CopilotChatMessageView: { Cursor: () => null },
  UseAgentUpdate: {},
  useAgent: () => ({ agent }),
  useRenderTool: (tool: Tool) => tools.push(tool),
}));
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: null, scores: null }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", theme_weights: {}, indicator_weights: {}, shortlist: [], map: {} } }),
}));

const draw = (element: ReactElement | null) =>
  renderToStaticMarkup(createElement(NextIntlClientProvider, { locale: "en", messages: en, timeZone: "Europe/London" } as never, element));

describe("a tool's card", () => {
  beforeAll(() => void draw(createElement(GenerativeUI)));

  it("is there for every tool with a line of its own", () => {
    expect(tools.map((t) => t.name).sort()).toEqual(Object.keys(en.Registry.working).sort());
  });

  // What CopilotKit's runtime closes a call with when its run ends first (finalize-events.mjs)
  it.each([
    '{"status":"error","reason":"missing_terminal_event","message":"Run ended without emitting a terminal event"}',
    '{"status":"stopped","reason":"stop_requested","message":"Run stopped by user"}',
    "{}",
    "[{}]",
    '"text"',
    "5",
  ])("is one line that says there is no result, for a result of %s", (result) => {
    for (const { name, render } of tools) {
      if (result.startsWith("[") && (name === "search_place" || name === "list_indicators")) continue;
      expect(draw(render({ status: "complete", result, parameters: {} })), name).toContain(`${name}: no result`);
    }
  });

  // The dot of a question that was stopped, or cut off, went on beating (#295)
  it("beats while its own question is being answered, and is a line that says so after it", () => {
    const [{ name, render }] = tools;
    const line = (question: string | null) =>
      draw(createElement(Answering, { value: question }, render({ status: "executing", parameters: {}, toolCallId: "c1" })));
    agent.messages = [{ id: "q1", role: "user" }, { id: "a1", role: "assistant", toolCalls: [{ id: "c1" }] }, { id: "q2", role: "user" }];
    expect(line("q1")).toContain("animate-pulse");
    for (const now of ["q2", null]) {
      expect(line(now)).toContain(`${name}: no result`);
      expect(line(now)).not.toContain("animate-pulse");
    }
  });
});
