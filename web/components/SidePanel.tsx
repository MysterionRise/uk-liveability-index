"use client";

import { CopilotChat } from "@copilotkit/react-core/v2";
import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { useLiveability } from "@/components/AppData";
import { Answering, EveryMessage, Question, useConversation, useNewestInView } from "@/components/Conversation";
import { useLocaleChoice } from "@/components/LocaleProvider";
import { MapFoldButton, useMapFold } from "@/components/MapFold";
import { type Tab, usePanel } from "@/components/PanelContext";
import { PartBoundary } from "@/components/PartFailure";
import { ShortlistFull, ShortlistFullTold } from "@/components/SavedAreas";
import { SuggestionList, useSuggestions } from "@/components/Suggestions";
import { FoldedCards } from "@/components/genui/Foldable";
import { AnalystPanel } from "@/components/panels/AnalystPanel";
import { AreaPanel } from "@/components/panels/AreaPanel";
import { ShortlistPanel } from "@/components/panels/ShortlistPanel";
import { WeightPanel } from "@/components/panels/WeightPanel";
import { assistantStatus } from "@/lib/api";
import { useCoverageName } from "@/lib/copy";

// CopilotKit's "+" menu lists attachments and tools; the app registers neither, so the
// button only ever rendered disabled (#231). A component slot that renders nothing drops it.
const NoAddMenu = () => null;
const NoBox = () => null;

export function SidePanel() {
  const t = useTranslations("SidePanel");
  const coverage = useCoverageName();
  const { state, update } = useLiveability();
  const { tab, setTab } = usePanel();
  const { locale } = useLocaleChoice();

  // The assistant replies in the page's language: it reads it from the shared state
  useEffect(() => {
    update((s) => (s.locale === locale ? s : { ...s, locale }));
  }, [locale, update]);

  const selected = state.map.selected;

  // The first message swaps CopilotKit's welcome layout for the chat layout, which mounts a
  // new input and leaves the focus on the page (#231). A message sent from the keyboard or
  // the send button asks the new input to take the focus; not on touch screens, where
  // the focus would pull the keyboard back over the reply.
  const [refocus, setRefocus] = useState(false);
  // A run that fails before the API answers (the API stopped or restarting) has no reply
  // to carry the error; the panel says so until the next message
  const [unreachable, setUnreachable] = useState(false);
  const askRefocus = () => {
    setUnreachable(false);
    if (!refocus && window.matchMedia("(pointer: fine)").matches) setRefocus(true);
  };
  // One button of CopilotKit's sends and stops, and goes out of use when a run ends with
  // nothing in the box. Whoever had just pressed it from the keyboard was left on nothing
  // (#372): the box takes the focus, in the same turn, before the browser drops it
  const chat = useRef<HTMLDivElement>(null);
  useNewestInView(chat, tab === "assistant", useMapFold().foldedFor);
  useEffect(() => {
    if (!chat.current) return;
    const watch = new MutationObserver((changes) => {
      for (const { target } of changes) {
        if (target !== document.activeElement || !(target as HTMLButtonElement).disabled) continue;
        if (window.matchMedia("(pointer: fine)").matches) chat.current?.querySelector("textarea")?.focus();
      }
    });
    watch.observe(chat.current, { subtree: true, attributes: true, attributeFilter: ["disabled"] });
    return () => watch.disconnect();
  }, []);
  // Without a working model key (or in the offline demo) the replies are recordings of
  // the suggested questions, and the panel says so (#239)
  const [{ recorded, turns }, setStatus] = useState<{ recorded: boolean | null; turns: number | null }>({ recorded: null, turns: null });
  useEffect(() => {
    let live = true;
    assistantStatus().then((is) => live && setStatus(is));
    return () => {
      live = false;
    };
  }, []);

  // Only a reload began a conversation again, and the API ends one at `turns` questions (#368)
  const conversation = useConversation(t("stopped"));
  const suggested = useSuggestions(recorded === false && conversation.questions === 0);
  const full = turns !== null && conversation.questions >= turns && !conversation.running;
  const startAgain = () => {
    conversation.startAgain();
    askRefocus();
    // On a touch screen the box would bring the keyboard up, and the button goes away
    if (!window.matchMedia("(pointer: fine)").matches) document.getElementById("tab-assistant")?.focus();
  };
  // On a phone the box that keeps the focus keeps the keyboard up, over the answer (#512)
  useEffect(() => {
    if (!conversation.questions || !window.matchMedia("((width < 48rem) or (height < 500px)) and (pointer: coarse)").matches) return;
    const input = chat.current?.querySelector("textarea");
    if (input && input === document.activeElement) input.blur();
  }, [conversation.questions]);
  // The box had the focus when the last answer began, and is gone when it ends
  const again = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (full && document.activeElement === document.body) again.current?.focus({ preventScroll: true });
  }, [full]);

  const tabs: [Tab, string][] = [
    ["assistant", t("tabs.assistant")],
    ["weights", t("tabs.weights")],
    ["area", t("tabs.area")],
    ["shortlist", state.shortlist.length ? t("shortlistCount", { count: state.shortlist.length }) : t("tabs.shortlist")],
    ...(state.mode === "analyst" ? [["analyst", t("tabs.analyst")] as [Tab, string]] : []),
  ];

  return (
    <aside
      className="flex h-full min-h-28 flex-col border-l border-[var(--border)] bg-[var(--surface-1)] md:min-h-0"
      data-testid="side-panel"
      // A button that takes something away gives the focus to another one, and a key that is held
      // down pressed that too: one Enter took off both limits of a budget (#625)
      onKeyDown={(e) => {
        if (e.repeat && e.key === "Enter" && (e.target as Element).matches("button, select")) e.preventDefault();
      }}
    >
      <div className="flex shrink-0 flex-wrap items-center gap-1 border-b border-[var(--border)] px-2">
        {/* No box of its own, or the analyst switch had a row to itself under two rows of tabs */}
        <div
          className="contents"
          role="tablist"
          aria-label={t("panels")}
          onKeyDown={(e) => {
            // Arrow keys move between tabs (WAI-ARIA tabs pattern)
            if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
            const ids = tabs.map(([id]) => id);
            const next = ids[(ids.indexOf(tab) + (e.key === "ArrowRight" ? 1 : ids.length - 1)) % ids.length];
            setTab(next);
            document.getElementById(`tab-${next}`)?.focus();
          }}
        >
          {tabs.map(([id, label]) => (
            <button
              key={id}
              id={`tab-${id}`}
              role="tab"
              aria-selected={tab === id}
              aria-controls={`panel-${id}`}
              tabIndex={tab === id ? 0 : -1}
              data-testid={`tab-${id}`}
              onClick={() => setTab(id)}
              className={`whitespace-nowrap border-b-2 px-2.5 py-2 text-sm ${
                tab === id
                  ? "border-[var(--text-primary)] font-medium text-[var(--text-primary)]"
                  : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {/* Outside the tablist: a tablist may only contain tabs */}
        <label
          className="ml-auto flex shrink-0 items-center gap-1.5 py-2 pl-2 text-xs text-[var(--text-secondary)]"
          title={t("analystTitle")}
          data-testid="analyst-label"
        >
          <input
            type="checkbox"
            data-testid="analyst-toggle"
            checked={state.mode === "analyst"}
            onChange={(e) => {
              const analyst = e.target.checked;
              update((s) => ({ ...s, mode: analyst ? "analyst" : "consumer" }));
              if (!analyst && tab === "analyst") setTab("assistant");
            }}
          />
          {/* Once on, the Analyst tab names it; the word would crowd the tabs off a narrow panel */}
          <span className={state.mode === "analyst" ? "sr-only" : ""}>{t("tabs.analyst")}</span>
        </label>
      </div>
      <div className="shrink-0">
        {/* There before its words are: a screen reader is told of a change */}
        <ShortlistFullTold />
        <div data-testid="shortlist-full">
          <ShortlistFull />
        </div>
      </div>
      {/* Under a map that is brought back to a conversation it asks for the height of the chat's row
          and its whole box: on a small phone in large text the box had ten pixels (#638). On a
          phone on its side the map is low as it is */}
      <div className={`min-h-7 grow basis-7 overflow-y-auto ${tab === "assistant" && conversation.questions > 0 ? "max-md:not-turned:basis-26" : ""}`}>
        {/* Keep the chat mounted so the conversation survives tab switches */}
        <div
          ref={chat}
          className={tab === "assistant" ? "flex h-full flex-col" : "hidden"}
          data-testid="chat"
          id="panel-assistant"
          role="tabpanel"
          onKeyDownCapture={(e) => {
            if (e.key !== "Enter" || e.shiftKey || !(e.target instanceof HTMLTextAreaElement)) return;
            // Enter on an empty box is nothing to send. CopilotKit's input reads it as
            // "stop" while a reply is on its way, so a second Enter after a question
            // cancelled the answer without a word (#236): it stops here. The Stop button
            // still stops
            if (!e.target.value.trim() && !e.nativeEvent.isComposing) {
              e.preventDefault();
              e.stopPropagation();
              return;
            }
            askRefocus();
          }}
          onClickCapture={(e) => {
            if (e.target instanceof Element && e.target.closest('[data-testid="copilot-send-button"]')) askRefocus();
          }}
        >
          {conversation.questions > 0 && (
            <div className={`flex flex-wrap items-center gap-x-3 border-b border-[var(--border)] px-3 text-xs ${full ? "md:not-turned:hidden" : ""}`}>
              <MapFoldButton />
              {!full && (
                <button
                  data-testid="new-conversation"
                  onClick={startAgain}
                  className="ml-auto py-1 text-[var(--text-secondary)] underline-offset-2 hover:text-[var(--text-primary)] hover:underline"
                >
                  {t("newConversation")}
                </button>
              )}
            </div>
          )}
          {(unreachable || conversation.unanswered) && (
            <p
              role="status"
              data-testid="chat-unreachable"
              className="border-b border-[var(--border)] px-3 py-2 text-xs text-[var(--text-secondary)]"
            >
              {t(unreachable ? "chatUnreachable" : "chatNoAnswer")}
            </p>
          )}
          {recorded && (
            <p
              role="note"
              data-testid="chat-recorded"
              className="border-b border-[var(--border)] px-3 py-1.5 text-xs text-[var(--text-secondary)]"
            >
              {t("chatRecorded")}
            </p>
          )}
          <PartBoundary key={conversation.number} what="panel" neighbour="#tab-assistant">
            <Answering value={conversation.answering}>
              <FoldedCards>
                <CopilotChat
                  className="min-h-0 flex-1"
                  // A reply opens at its start: the question is pinned to the top of the panel
                  // and the answer grows below it. Following the bottom, as the default does,
                  // left only the tail of a tall card on show, most of all on a phone (#231)
                  autoScroll="pin-to-send"
                  messageView={{ children: EveryMessage, userMessage: { messageRenderer: Question } }}
                  // On a phone it is at the end of the answer then (EveryMessage), and what is left here
                  // is the room for the ring around the box
                  disclaimer={conversation.questions > 0 ? "sheet:invisible sheet:h-2 sheet:overflow-hidden sheet:p-0!" : undefined}
                  suggestionView={{ container: SuggestionList, "aria-label": suggested }}
                  onStop={conversation.running ? conversation.stop : undefined}
                  onError={(event) => {
                    // A stopped run (a second Enter, leaving the page) is not a failure
                    const error = "error" in event ? event.error : undefined;
                    if (!error?.message || error.name === "AbortError" || /aborted|unmounted/i.test(error.message)) {
                      return;
                    }
                    setUnreachable(true);
                  }}
                  labels={{
                    assistantMessageToolbarCopyMessageLabel: t("copyMessage"),
                    userMessageToolbarCopyMessageLabel: t("copyMessage"),
                    chatInputPlaceholder: t("chatPlaceholder"),
                    welcomeMessageText: t("chatWelcome"),
                    chatDisclaimerText: t("chatDisclaimer"),
                    // One button, two jobs: it sends, and while a reply is on its way it stops.
                    // Named through the labels, CopilotKit switches the name with the job; an
                    // aria-label on the slot said "Send" on the Stop button too (#236)
                    chatInputToolbarSendButtonLabel: t("send"),
                    chatInputToolbarStopButtonLabel: t("stop"),
                  }}
                  // The box stops at the longest message the assistant reads
                  // (MAX_USER_MESSAGE_CHARS, #214)
                  input={
                    full
                      ? NoBox
                      : {
                          autoFocus: refocus,
                          textArea: { maxLength: 4000 },
                          addMenuButton: NoAddMenu,
                        }
                  }
                />
              </FoldedCards>
            </Answering>
          </PartBoundary>
          {full && (
            <div className="border-t border-[var(--border)] px-4 py-3 text-sm" data-testid="chat-full">
              <p className="mb-2 text-[var(--text-secondary)]">{t("chatFull", { turns })}</p>
              <button
                ref={again}
                data-testid="new-conversation"
                onClick={startAgain}
                className="btn"
              >
                {t("newConversation")}
              </button>
            </div>
          )}
        </div>
        {tab !== "assistant" && (
          <div id={`panel-${tab}`} role="tabpanel" aria-labelledby={`tab-${tab}`}>
            {/* A card that failed is not in the way of the next area's (#383) */}
            <PartBoundary key={tab === "area" ? `area ${selected}` : tab} what="panel" neighbour={`#tab-${tab}`}>
              {tab === "weights" && <WeightPanel />}
              {tab === "area" && <AreaPanel />}
              {tab === "shortlist" && <ShortlistPanel />}
              {tab === "analyst" && <AnalystPanel />}
            </PartBoundary>
          </div>
        )}
      </div>
    </aside>
  );
}
