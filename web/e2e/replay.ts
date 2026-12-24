import type { Page } from "@playwright/test";

interface Run {
  threadId: string;
  runId: string;
  messages: { id: string; role: string; content?: string; toolCalls?: unknown[]; toolCallId?: string }[];
  state: Record<string, unknown>;
}

/** What the relay streams for a tool call and its result, or for the call alone. */
export const toolCall = (id: string, toolCallName: string, args: object, result?: string) => [
  { type: "TOOL_CALL_START", toolCallId: id, toolCallName, parentMessageId: `${id}-m` },
  { type: "TOOL_CALL_ARGS", toolCallId: id, delta: JSON.stringify(args) },
  { type: "TOOL_CALL_END", toolCallId: id },
  ...(result === undefined ? [] : [{ type: "TOOL_CALL_RESULT", messageId: `${id}-r`, toolCallId: id, content: result }]),
];

export const say = (id: string, delta: string) => [
  { type: "TEXT_MESSAGE_START", messageId: id, role: "assistant" },
  { type: "TEXT_MESSAGE_CONTENT", messageId: id, delta },
  { type: "TEXT_MESSAGE_END", messageId: id },
];

/** Stands in for the assistant behind the chat: every question is answered with the events
 * that `answer` makes for it (its number counts from 1), between a start and an end of the
 * run unless they bring an end of their own. Gives back the runs as they were asked for. */
export async function replay(page: Page, answer: (n: number, run: Run) => object[]): Promise<Run[]> {
  const runs: Run[] = [];
  await page.route("**/api/copilotkit/agent/default/run", async (route) => {
    const run = route.request().postDataJSON() as Run;
    runs.push(run);
    const { threadId, runId } = run;
    const events = answer(runs.length, run) as { type: string }[];
    const ends = events.some((e) => e.type === "RUN_ERROR" || e.type === "RUN_FINISHED");
    const whole = [{ type: "RUN_STARTED", threadId, runId }, ...events, ...(ends ? [] : [{ type: "RUN_FINISHED", threadId, runId }])];
    await route.fulfill({
      headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
      body: whole.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""),
    });
  });
  return runs;
}
