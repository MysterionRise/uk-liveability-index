import { type IncomingMessage, type ServerResponse, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import type { Page } from "@playwright/test";

export interface Run {
  threadId: string;
  runId: string;
  messages: { id: string; role: string; content?: string; toolCalls?: { id: string }[]; toolCallId?: string }[];
  state: Record<string, unknown> & { map: Record<string, unknown> };
}
type Event = { type: string } & Record<string, unknown>;
type Events = Iterable<Event> | AsyncIterable<Event>;

/** What the relay streams for a tool call and its result, or for the call alone. */
export const toolCall = (id: string, toolCallName: string, args: object, result?: string): Event[] => [
  { type: "TOOL_CALL_START", toolCallId: id, toolCallName, parentMessageId: `${id}-m` },
  { type: "TOOL_CALL_ARGS", toolCallId: id, delta: JSON.stringify(args) },
  { type: "TOOL_CALL_END", toolCallId: id },
  ...(result === undefined ? [] : [{ type: "TOOL_CALL_RESULT", messageId: `${id}-r`, toolCallId: id, content: result }]),
];

export const say = (id: string, delta: string): Event[] => [
  { type: "TEXT_MESSAGE_START", messageId: id, role: "assistant" },
  { type: "TEXT_MESSAGE_CONTENT", messageId: id, delta },
  { type: "TEXT_MESSAGE_END", messageId: id },
];

/** The end of a reply that breaks off, with no word that the run is over. */
export const CUT: Event = { type: "CUT" };

/** A point in an answer that the test lets it past. */
export function gate() {
  let open = () => {};
  const passed = new Promise<void>((go) => (open = go));
  return { open, passed };
}

/**
 * Stands in for the assistant behind the chat: every question is answered with the events
 * that `answer` makes for it (its number counts from 1), as they are made, between a start
 * and an end of the run unless they bring an end of their own. Gives back the runs as they
 * were asked for. The events come from a server of the test's own, since a reply that
 * Playwright makes up arrives all at once.
 */
export async function replay(page: Page, answer: (n: number, run: Run) => Events): Promise<Run[]> {
  const runs: Run[] = [];
  const reply = async (req: IncomingMessage, res: ServerResponse) => {
    let body = "";
    for await (const part of req) body += part;
    const run = JSON.parse(body) as Run;
    runs.push(run);
    const { threadId, runId } = run;
    const write = (event: Event) => void res.write(`data: ${JSON.stringify(event)}\n\n`);
    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
    write({ type: "RUN_STARTED", threadId, runId });
    let over = false;
    for await (const event of answer(runs.length, run)) {
      if (event === CUT) return void res.end();
      over ||= event.type === "RUN_ERROR" || event.type === "RUN_FINISHED";
      write(event);
    }
    if (!over) write({ type: "RUN_FINISHED", threadId, runId });
    res.end();
  };
  const server = createServer((req, res) => void reply(req, res).catch(() => res.destroy()));
  await new Promise<void>((up) => server.listen(0, "127.0.0.1", up));
  page.once("close", () => {
    server.closeAllConnections();
    server.close();
  });
  const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
  await page.route("**/api/copilotkit/agent/default/run", (route) => route.continue({ url }));
  return runs;
}
