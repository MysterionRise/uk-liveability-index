import { NextIntlClientProvider } from "next-intl";
import { type ReactElement, createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

import en from "@/messages/en.json";

import { GenerativeUI } from "./registry";

interface Tool {
  name: string;
  render: (call: { status: string; result?: string; parameters: object }) => ReactElement | null;
}
const tools = vi.hoisted(() => [] as Tool[]);
vi.mock("@copilotkit/react-core/v2", () => ({ useRenderTool: (tool: Tool) => tools.push(tool) }));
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
});
