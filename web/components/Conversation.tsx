"use client";

import { CopilotChatMessageView, UseAgentUpdate, useAgent, useCopilotChatConfiguration, useCopilotKit } from "@copilotkit/react-core/v2";
import { type ComponentProps, type RefObject, createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";

import { closeTurn, isUnanswered } from "@/lib/conversation";

const RUNS = [UseAgentUpdate.OnRunStatusChanged];

/** The conversation as the panel around it needs it: how many questions it has, whether one is
 * being answered or got no answer, a way to stop one and a way to begin again. `stopped` is
 * what the assistant says of a question that was stopped. */
export function useConversation(stopped: string) {
  const { agent } = useAgent({ updates: RUNS });
  const { copilotkit } = useCopilotKit();
  const thread = useCopilotChatConfiguration();
  const [number, setNumber] = useState(0);

  // A question that was stopped. Its turn is closed when its run is over, since what the run
  // still brings would be written over it; CopilotKit holds a further question back until then
  const stopping = useRef<string | null>(null);
  const stop = () => {
    stopping.current = agent.messages.findLast(({ role }) => role === "user")?.id ?? null;
    copilotkit.stopAgent({ agent });
  };
  useEffect(() => {
    const { unsubscribe } = agent.subscribe({
      onRunFinalized: () => {
        if (stopping.current) agent.setMessages(closeTurn(agent.messages, stopping.current, stopped));
        stopping.current = null;
      },
    });
    return unsubscribe;
  }, [agent, stopped]);

  // Both a new thread and, by its `number`, a chat that is mounted afresh. CopilotKit's runtime
  // refuses a question on a thread whose last run is still being stopped; and a chat that sees
  // its thread change empties the agent's state, which is the page's: the map, the weights and
  // the shortlist
  const startAgain = () => {
    if (agent.isRunning) copilotkit.stopAgent({ agent });
    const forget = () => agent.setMessages([]);
    // What the old run had left to say arrives before it lets go
    void agent.detachActiveRun().then(forget);
    forget();
    thread?.startNewThread();
    setNumber((n) => n + 1);
  };

  const questions = agent.messages.filter(({ role }) => role === "user");
  return {
    number,
    answering: agent.isRunning ? (questions.at(-1)?.id ?? null) : null,
    running: agent.isRunning,
    questions: questions.length,
    unanswered: !agent.isRunning && isUnanswered(agent.messages),
    stop,
    startAgain,
  };
}

type MessageList = NonNullable<ComponentProps<typeof CopilotChatMessageView>["children"]>;

/**
 * Every message of the conversation. Past fifty CopilotKit keeps only those near the pane's
 * position in the page, and the question just sent is not one of them once the pane is a few
 * messages behind: nothing brought it into view, and each turn put it further away (#418). It
 * does so unless it is handed the list like this. A conversation ends at 30 questions.
 */
export const EveryMessage: MessageList = ({ messageElements, messages, isRunning, interruptElement }) => (
  <div data-testid="copilot-message-list" className="copilotKitMessages cpk:flex cpk:flex-col">
    {messageElements}
    {interruptElement}
    {isRunning && messages.at(-1)?.role !== "reasoning" && (
      <div className="cpk:mt-2">
        <CopilotChatMessageView.Cursor />
      </div>
    )}
  </div>
);

/** The id of the question that is being answered. The chat's parts can't ask the agent
 * themselves: it tells the end of a run only to those who listened when the run began, and a
 * tool's chip comes later than that. */
export const Answering = createContext<string | null>(null);

/** Whether the result of a tool call may still come: it belongs to the question that is being
 * answered now. */
export function useIsOnItsWay(call: string): boolean {
  const question = useContext(Answering);
  const { agent } = useAgent({ updates: [] });
  const asked = agent.messages.findIndex(({ id }) => id === question);
  return asked >= 0 && agent.messages.slice(asked + 1).some((m) => m.role === "assistant" && m.toolCalls?.some(({ id }) => id === call));
}

/** Brings the newest question to the top of the chat when the chat comes on show. CopilotKit
 * does so when a question is sent, and after a page of text, but there it aims before the
 * answers have their text, and lands some questions too early. So the question is kept in its
 * place while the messages above it grow, until the visitor scrolls or types. The same when a
 * question folds the map away (`foldedFor`): CopilotKit has aimed by then, in the lower chat. */
export function useNewestInView(chat: RefObject<HTMLElement | null>, shown: boolean, foldedFor: number) {
  const { agent } = useAgent({ updates: RUNS });
  useLayoutEffect(() => {
    const panel = chat.current;
    if (!panel || !shown || !agent.messages.some(({ role }) => role === "user")) return;
    let frame = 0;
    let looks = 0;
    let list: Element | null = null;
    const look = () => {
      const now = panel.querySelector('[data-testid="copilot-message-list"]');
      // After a page of text the chat takes some frames to draw its messages
      if (!now) {
        if (looks++ < 300) frame = requestAnimationFrame(look);
        return;
      }
      // And it soon draws them afresh. The list that is gone tells of a last change of its height
      if (now !== list) grown.observe(now);
      list = now;
      const newest = [...now.querySelectorAll('[data-testid="copilot-user-message"]')].at(-1);
      let pane = now.parentElement;
      while (pane && pane !== panel && getComputedStyle(pane).overflowY !== "auto") pane = pane.parentElement;
      if (!newest || !pane) return;
      // Its bubble is 16 px below the edge, as CopilotKit has it
      const top = newest.getBoundingClientRect().top + parseFloat(getComputedStyle(newest).paddingTop);
      pane.scrollTop += top - pane.getBoundingClientRect().top - 16;
    };
    const grown = new ResizeObserver(look);
    look();
    const stop = () => {
      cancelAnimationFrame(frame);
      grown.disconnect();
    };
    const touches = ["wheel", "touchstart", "pointerdown", "keydown"];
    for (const touch of touches) panel.addEventListener(touch, stop, { passive: true });
    return () => {
      stop();
      for (const touch of touches) panel.removeEventListener(touch, stop);
    };
  }, [agent, chat, shown, foldedFor]);
}
