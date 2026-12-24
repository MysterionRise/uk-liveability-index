"use client";

import { CopilotChatMessageView, UseAgentUpdate, useAgent, useCopilotChatConfiguration, useCopilotKit } from "@copilotkit/react-core/v2";
import { type ComponentProps, type RefObject, useLayoutEffect, useState } from "react";

const RUNS = [UseAgentUpdate.OnRunStatusChanged];

/** The conversation as the panel around it needs it: how many questions it has, whether one is
 * being answered, and a way to begin another. */
export function useConversation() {
  const { agent } = useAgent({ updates: RUNS });
  const { copilotkit } = useCopilotKit();
  const thread = useCopilotChatConfiguration();
  const [number, setNumber] = useState(0);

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

  return {
    number,
    running: agent.isRunning,
    questions: agent.messages.filter(({ role }) => role === "user").length,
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

/** Brings the newest question to the top of the chat when the chat comes on show. CopilotKit
 * does so when a question is sent, and after a page of text, but there it aims before the
 * answers have their text, and lands some questions too early. So the question is kept in its
 * place while the messages above it grow, until the visitor scrolls or types. */
export function useNewestInView(chat: RefObject<HTMLElement | null>, shown: boolean) {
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
  }, [agent, chat, shown]);
}
