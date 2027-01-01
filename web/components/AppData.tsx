"use client";

/**
 * App-wide data and state:
 * - manifest + scores loaded once from the static data server
 * - the shared assistant state (AG-UI), read and written through useLiveability()
 * - scores recomputed in the browser for the current weights (useScores)
 */
import { UseAgentUpdate, useAgent } from "@copilotkit/react-core/v2";
import { useLocale, useTranslations } from "next-intl";
import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { budgetIn } from "@/lib/api";
import { boxOf, neighbourhoodMeans, neighbourhoodsIn, tierOf } from "@/lib/areas";
import {
  LoadError,
  type Manifest,
  type ScoreData,
  headlineWithin,
  loadBuild,
  loadManifest,
  nationsWithValues,
  sameScores,
  scoredIndicators,
  themeGaps,
} from "@/lib/data";
import {
  MIN_THEME_COVERAGE,
  type ScoreResult,
  type Standing,
  aggregate,
  headlinePercentile,
  percentileRank,
  percentileWithin,
  scoreLsoas,
  standingsIn,
} from "@/lib/scoring";
import type { LiveabilityState as WireState } from "@/lib/contracts.gen";
import { DEFAULT_STATE, type LiveabilityState, effectiveWeights, normaliseState, withPageBox, withoutBox } from "@/lib/state";
import { labelsFor } from "@/lib/labels";
import { layerReading } from "@/lib/layerWording";
import { type SavedProfile, asKept, cleanProfile, fromLink, isLinked, profileState, readSavedProfile, saveProfile, savedFromState } from "@/lib/profileStore";
import { readShortlist, saveShortlist } from "@/lib/shortlistStore";
import { encodeHash, readHash, writeHash } from "@/lib/urlState";
import { useEntryNotes } from "@/lib/entryNotes";

interface DataContext {
  manifest: Manifest | null;
  scores: ScoreData | null;
  /** Why the data is not here after the last try. Never set over scores that are */
  error: LoadError | null;
  /** The visitor asked for another try, and it is under way */
  retrying: boolean;
  retry: () => void;
}

const Ctx = createContext<DataContext>({ manifest: null, scores: null, error: null, retrying: false, retry: () => {} });

/** Fired when a link pasted into an open tab was followed, or could not be read; detail is
 * the area it names. */
export const LINK_ARRIVED = "lix:link-arrived";

/** Fired when the visitor, and not the assistant, sends the map somewhere. */
export const MAP_ASKED = "lix:map-asked";

// Only the map page needs the scores file, the largest download of the site: pages of
// text (and the not-found page) need the manifest alone (#188). Only its address holds the
// view: theirs may name a heading (#371)
const MAP_ROUTE = /^\/?$/;

/** The manifest and the scores of one build. Once they are here they stay until those of
 * another build are here too: a check that fails on the way back from a page of text used to
 * put an error in place of a map that worked (#367). */
export function DataProvider({ children }: { children: React.ReactNode }) {
  const [value, setValue] = useState<Omit<DataContext, "retry">>({ manifest: null, scores: null, error: null, retrying: false });
  const [attempt, setAttempt] = useState(0);
  const here = useRef(value);
  useEffect(() => {
    here.current = value;
  }, [value]);
  const pathname = usePathname();
  const docsOnly = !MAP_ROUTE.test(pathname ?? "/");
  useEffect(() => {
    // A page of text is about the build that the tab holds
    if (docsOnly && here.current.manifest) return;
    const stop = new AbortController();
    const { signal } = stop;
    const settle = (news: Partial<DataContext>) => {
      if (!signal.aborted) setValue((v) => ({ ...v, error: null, retrying: false, ...news }));
    };
    (async () => {
      const { manifest: old, scores: drawn } = here.current;
      try {
        const manifest = await loadManifest(signal);
        if (docsOnly) return settle({ manifest });
        if (drawn && sameScores(manifest, old)) {
          return settle(manifest.generated_at === old?.generated_at ? {} : { manifest });
        }
        // Half of it is here, and the page with it; an old failure of the scores stands
        // until they come
        if (!drawn && !signal.aborted) setValue((v) => ({ ...v, manifest, error: v.manifest && v.error }));
        settle(await loadBuild(manifest, signal));
      } catch (e) {
        if (drawn) console.warn("The map stays as it was", e);
        // A page of text says nothing of it: the map asks again
        settle(drawn || docsOnly ? {} : { error: e instanceof LoadError ? e : new LoadError(String((e as Error)?.message ?? e)) });
      }
    })();
    return () => stop.abort();
  }, [docsOnly, attempt]);
  const retry = useCallback(() => {
    setValue((v) => ({ ...v, retrying: true }));
    setAttempt((n) => n + 1);
  }, []);
  const context = useMemo(() => ({ ...value, retry }), [value, retry]);
  return <Ctx.Provider value={context}>{children}</Ctx.Provider>;
}

export const useData = () => useContext(Ctx);

interface StateContext {
  state: LiveabilityState;
  update: (fn: (s: LiveabilityState) => LiveabilityState) => void;
  /** The active profile when a link brought it: shown, not saved (#341) */
  link: SavedProfile | null;
  /** From here on the active profile is the reader's own: they kept it, or chose theirs */
  leaveLink: () => void;
  /** The address held something that is no view, and the view has not changed since */
  unread: boolean;
}

const StateCtx = createContext<StateContext>({ state: DEFAULT_STATE, update: () => {}, link: null, leaveLink: () => {}, unread: false });

/** The shareable view, whatever language it is read in. */
const viewOf = (state: LiveabilityState) => encodeHash({ ...state, locale: DEFAULT_STATE.locale });

/** What the page itself has handed to an agent. An agent keeps a copy of what it is given,
 * so the page sees its own push come back as a new object: that is an echo, not a snapshot
 * from the assistant, and must never replace page state that has moved on since (#252). */
const pushedByPage = new WeakSet<object>();

/** Gives an agent the page's state and remembers the copy it made of it. */
function push(agent: { setState: (state: LiveabilityState) => void; state?: unknown }, next: LiveabilityState) {
  agent.setState(next);
  if (agent.state && typeof agent.state === "object") pushedByPage.add(agent.state);
}

/** A link that came while the page was being made: after its first look at the address, and
 * before it listens. Next.js writes the address that it began with over such a one (#674), so the
 * newest is kept as it comes: `popstate` is told with the change, `hashchange` later (#681). */
let missed: string | null = null;
const keepMissed = () => void (missed = window.location.hash);
if (typeof window !== "undefined") window.addEventListener("popstate", keepMissed);

/**
 * The page owns the view state (preset, weights, map, shortlist) and mirrors it into the
 * assistant's shared AG-UI state:
 * - user changes update the page state and are pushed to the agent;
 * - the agent's snapshots (the assistant set weights or highlighted areas) update the page;
 * - a new agent instance (CopilotKit swaps in the runtime's agent once it connects, a few
 *   seconds after load) is given the current state, so early changes aren't lost; every
 *   change goes to the agent of the moment (`commit`), never to one captured earlier;
 * - on the map the URL hash mirrors the shareable part, whatever was pasted over it, and
 *   a shared link seeds the first state; without one, the profile this browser keeps (lix.profile) does, and while a profile
 *   is active the saved copy follows the sliders, unless a link brought the profile;
 * - the state the page gives out holds only the themes, measures, presets and layers of
 *   the manifest (`normaliseState`). The address and the saved copies are read before the
 *   manifest arrives, so they are checked again when it does; a weight of the saved
 *   profile that this manifest has nothing for stays in the saved copy (`asKept`);
 * - the shortlist this browser keeps (lix.shortlist) seeds the first state and follows
 *   every change, so an area saved before the Shortlist tab opens is never lost.
 */
export function LiveabilityStateProvider({ children }: { children: React.ReactNode }) {
  const { agent } = useAgent({ updates: [UseAgentUpdate.OnStateChanged] });
  const [opening] = useState(() => {
    const hash = readHash();
    const saved = typeof window === "undefined" ? null : readSavedProfile();
    if (Object.keys(hash).length) return fromLink(normaliseState({ ...DEFAULT_STATE, ...hash } as Partial<WireState>), saved);
    const seed = saved ? profileState(saved) : {};
    return { state: normaliseState({ ...DEFAULT_STATE, ...seed } as Partial<WireState>), link: null };
  });
  const { manifest, scores } = useData();
  const onMap = MAP_ROUTE.test(usePathname() ?? "/");
  useEntryNotes();
  // The view on show when the address held what is no view: that is said until it changes
  const [unreadOver, setUnreadOver] = useState<string | null>(null);
  const [held, setState] = useState<LiveabilityState>(opening.state);
  // The same object while there is nothing to take out of it
  const state = useMemo(() => normaliseState(held, manifest), [held, manifest]);
  const [arrived, setArrived] = useState<SavedProfile | null>(opening.link);
  const shared = useMemo(() => cleanProfile(arrived, manifest), [arrived, manifest]);
  const link = isLinked(state, shared) ? shared : null;
  const latest = useRef(state);
  const pushedTo = useRef<unknown>(null);

  // The agent of the moment. Anything asynchronous (the lookup below) must not keep the
  // agent it started with: after the swap a write to the placeholder is lost, and the page
  // used to take the new agent's copy of the older state as news, undoing the write (#252)
  const agentRef = useRef(agent);
  useLayoutEffect(() => {
    agentRef.current = agent;
  }, [agent]);
  // Every change the page makes: its own state, and the agent's copy of it
  const commit = useCallback((next: LiveabilityState) => {
    latest.current = next;
    setState(next);
    push(agentRef.current, next);
  }, []);

  // A shared link names an area but no view: take the recipient there once the data is
  // in (the hash never carries the map's position)
  const flownTo = useRef<string | null>(null);
  const flyToSelected = useCallback(() => {
    const code = latest.current.map.selected;
    if (!scores || !code || latest.current.map.bbox || flownTo.current === code) return;
    flownTo.current = code;
    if (!tierOf(scores, code)) return;
    boxOf(code)
      .then((bbox) => {
        if (!bbox || latest.current.map.selected !== code) return;
        commit({ ...latest.current, map: { ...latest.current.map, bbox } });
      })
      .catch((error) => {
        // Not final: the next link or hash change may try again
        if (flownTo.current === code) flownTo.current = null;
        if (process.env.NODE_ENV !== "production") console.warn("Couldn't look up the selected area's position", error);
      });
  }, [scores, commit]);
  useEffect(() => {
    flyToSelected();
  }, [flyToSelected]);

  // A link pasted into an open tab changes only the hash: follow it (our own writes use
  // replaceState, which fires no hashchange). The link replaces the shareable state, as
  // a fresh load would, and keeps what is this browser's own (shortlist, mode, language);
  // the assistant is told, so its next answer starts from the view the user sees, the
  // map goes to the area it names and the side panel opens its profile. What cannot be read
  // makes way for the view that is on show, and the page says so
  const address = useRef<string | null>(null);
  // What the page last read there or wrote itself, while it is on the map. Another one, in an
  // entry without Next.js's notes, is a link that the browser will tell of in a moment (the event
  // follows the address by some milliseconds): written over in between, it was lost (#674)
  const known = useRef<string | null>(null);
  const write = useCallback((encoded: string) => {
    writeHash(encoded);
    known.current = window.location.hash;
  }, []);
  useEffect(() => {
    const onHash = () => {
      // A heading of a page of text; or Back from one, which brings the view the page has.
      // The HTML standard has this event there, and browsers have so far left it out
      if (!MAP_ROUTE.test(window.location.pathname)) return;
      known.current = window.location.hash;
      if (window.location.hash === `#${address.current}`) return;
      const hash = readHash();
      if (!Object.keys(hash).length) {
        if (window.location.hash) {
          setUnreadOver(viewOf(latest.current));
          window.dispatchEvent(new CustomEvent(LINK_ARRIVED, { detail: null }));
        }
        if (address.current !== null) write(address.current);
        return;
      }
      const s = latest.current;
      // The saved copy is whole, so it is compared before the manifest has its say (`state`)
      const { state: next, link: brought } = fromLink(
        normaliseState({
          ...DEFAULT_STATE,
          ...hash,
          shortlist: s.shortlist,
          mode: s.mode,
          locale: s.locale,
        } as Partial<WireState>),
        readSavedProfile(),
      );
      commit(next);
      setArrived(brought);
      flownTo.current = null;
      flyToSelected();
      window.dispatchEvent(new CustomEvent(LINK_ARRIVED, { detail: next.map.selected }));
    };
    // Back or Forward to a view of the page's own, which has the notes: followed as the address
    // changes. What the page wrote before `hashchange` came went over the step (#681)
    const onStep = () => {
      if (window.history.state && known.current !== null) onHash();
    };
    window.addEventListener("hashchange", onHash);
    window.addEventListener("popstate", onStep);
    return () => {
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("popstate", onStep);
    };
  }, [commit, flyToSelected, write]);

  // Snapshots from the assistant replace the page state (adjusted during render, not in an
  // effect). The page's own pushes coming back are not snapshots: see pushedByPage
  const [seenAgentState, setSeenAgentState] = useState<unknown>(agent.state);
  if (agent.state !== seenAgentState) {
    setSeenAgentState(agent.state);
    const incoming = agent.state as Partial<WireState> | undefined;
    if (incoming && Object.keys(incoming).length && !pushedByPage.has(incoming)) {
      setState(withPageBox(held, seenAgentState, normaliseState(incoming, manifest)));
    }
  }

  // A link can be cut short in a message, too. Before the effect below writes over it, and
  // after the first frame, which has to match the server's
  useEffect(() => {
    if (MAP_ROUTE.test(window.location.pathname) && window.location.hash && !Object.keys(readHash()).length) {
      setUnreadOver(viewOf(latest.current));
    }
  }, []);

  const restored = useRef(false);
  useEffect(() => {
    // Something was taken out: the assistant's copy goes without it too
    if (state !== held) push(agentRef.current, state);
    latest.current = state;
    const saved = readSavedProfile();
    const own = asKept(state, saved, link, manifest);
    address.current = encodeHash(own);
    const arriving = !window.history.state && window.location.hash !== "" && window.location.hash !== known.current;
    if (!onMap) known.current = null;
    else if (!arriving) write(address.current);
    // Never write the empty first frame over a saved list: persist once it has been read
    if (restored.current || state.shortlist.length) {
      restored.current = true;
      saveShortlist(state.shortlist);
    }
    const next = savedFromState(own, saved, link);
    if (next) saveProfile(next);
  }, [state, held, link, manifest, onMap, write]);

  // A new agent instance starts empty: hand it the current view
  useEffect(() => {
    if (pushedTo.current === agent) return;
    pushedTo.current = agent;
    push(agent, latest.current);
  }, [agent]);

  // A question leaves without the map's box (withoutBox). What the agent holds from then to
  // the first event of its answer is still the page's own, and not a snapshot
  useEffect(() => {
    let leaving = false;
    const { unsubscribe } = agent.subscribe({
      onRunInitialized: ({ state }) => {
        leaving = true;
        return { state: withoutBox(state) };
      },
      onStateChanged: ({ agent: { state } }) => {
        if (leaving && state && typeof state === "object") pushedByPage.add(state);
      },
      onEvent: () => {
        leaving = false;
      },
    });
    return unsubscribe;
  }, [agent]);

  // The shortlist this browser keeps joins the state right after mount (not in the first
  // render, which must match the server's), merged with anything already there. Declared
  // after the two effects above on purpose: effects run in declaration order, and on the
  // first frame the state effect records that frame in `latest` and the agent effect hands
  // it to the assistant. Run before them, this merge was undone by both (the assistant's
  // snapshot, without the list, replaced the page state in the next render), so a saved
  // list never showed in the production build; development hid it, because StrictMode
  // runs mount effects twice and the second pass skips the hand-over (#217).
  useEffect(() => {
    const saved = readShortlist();
    if (!saved.length) return;
    const s = latest.current;
    const codes = new Set(s.shortlist.map((i) => i.code));
    commit({ ...s, shortlist: [...saved.filter((i) => !codes.has(i.code)), ...s.shortlist] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // After the effects above, like the saved list, and for the same reason. The address has the
  // link again before Next.js's own first effect, which goes to what it finds there
  useEffect(() => {
    window.removeEventListener("popstate", keepMissed);
    if (!missed) return;
    writeHash(missed.slice(1));
    missed = null;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, []);

  const update = useCallback(
    (fn: (s: LiveabilityState) => LiveabilityState) => {
      const { bbox } = latest.current.map;
      const next = fn(latest.current);
      commit(next);
      if (next.map.bbox && next.map.bbox !== bbox) window.dispatchEvent(new Event(MAP_ASKED));
    },
    [commit],
  );

  // A profile that was saved before v0.8.0 has its budget in its words alone. The assistant
  // reads it there, and the page said so only once a question had been asked (#625)
  const words = state.profile && !state.profile.conditions && state.profile.description;
  // Asked for once, and the answer is still there for who chose a preset before it came, and then
  // their own profile again
  const reading = useRef<{ words: string; budget: ReturnType<typeof budgetIn> }>(null);
  useEffect(() => {
    if (!words) return;
    if (reading.current?.words !== words) reading.current = { words, budget: budgetIn(words) };
    reading.current.budget.then(
      (conditions) => update((s) => (s.profile?.description === words && !s.profile.conditions ? { ...s, profile: { ...s.profile, conditions } } : s)),
      // It is asked for again at the next visit, and lists are held to it all the same
      () => {},
    );
  }, [words, update]);

  const leaveLink = useCallback(() => setArrived(null), []);

  const unread = unreadOver !== null;
  if (unread && unreadOver !== viewOf(state)) setUnreadOver(null);
  const value = useMemo(() => ({ state, update, link, leaveLink, unread }), [state, update, link, leaveLink, unread]);
  return <StateCtx.Provider value={value}>{children}</StateCtx.Provider>;
}

/** The view state shared with the assistant, plus an updater that syncs it. */
export const useLiveability = () => useContext(StateCtx);

export interface LayerValues {
  /** Percentile (0–100) per LSOA for the active layer (NaN = no value) */
  lsoa: Float64Array;
  /** The layer's 0–100 score per LSOA before ranking (what the histogram shows) */
  score: Float64Array;
  /** Where the area of a code stands on a measure's layer, for what is said of it: the map's colour
   * is the middle of its equals. Of a council the averages of its small areas' */
  standing?: (code: string) => Standing | null;
  /** Of a neighbourhood its percentile among the neighbourhoods, of a council the average of its
   * small areas' percentiles; none without a value */
  msoa: Map<string, number>;
  lad: Map<string, number>;
  result: ScoreResult;
  label: string;
  /** The layer's measure or theme by name, without the comparison; none for the overall score */
  measure?: string;
  /** Theme of the active layer (a theme, or the indicator's theme); none for the overall score */
  theme?: string;
  /** The nations with a value on the layer, when they are not all of the build's */
  nations: string[] | null;
  /** Why the map shows nothing: every theme weight is 0 */
  notice?: string;
}

/** Scores for the current weights and the values the map colours by. */
export function useScores(state: LiveabilityState): LayerValues | null {
  const t = useTranslations("Map");
  const locale = useLocale();
  const { manifest, scores } = useData();
  // Recompute only when the weighting changes, not on every map move
  const themeKey = JSON.stringify(state.theme_weights);
  const indicatorKey = JSON.stringify(state.indicator_weights);
  const preset = state.preset;
  const weights = useMemo(() => {
    if (!manifest) return null;
    return effectiveWeights(manifest, {
      ...DEFAULT_STATE,
      preset,
      theme_weights: JSON.parse(themeKey),
      indicator_weights: JSON.parse(indicatorKey),
    });
  }, [manifest, preset, themeKey, indicatorKey]);
  const result = useMemo(() => {
    if (!manifest || !scores || !weights) return null;
    performance.mark("lix-score-start");
    // Each area's nation says which indicators apply to it and which themes it cannot
    // have, so a Scottish area is scored from what Scotland publishes (lix_core.scoring)
    const r = scoreLsoas(
      scores.indicators,
      scoredIndicators(manifest),
      weights.themes,
      weights.indicators,
      MIN_THEME_COVERAGE,
      scores.nation,
      themeGaps(manifest),
    );
    performance.measure("lix-score", "lix-score-start");
    return r;
  }, [manifest, scores, weights]);

  return useMemo(() => {
    if (!manifest || !scores || !result) return null;
    performance.mark("lix-rank-start");
    const layer = state.map.layer || "overall";
    let lsoa: Float64Array;
    let score: Float64Array;
    let label: string;
    let measure: string | undefined;
    let theme: string | undefined;
    let hundredths = false;
    // Colour by percentile: scores bunch in the middle of 0–100, so percentiles use the
    // whole colour ramp and read as "better than X% of the UK"
    if (layer.startsWith("theme:") && result.themes[layer.slice(6)]) {
      const t = layer.slice(6);
      lsoa = result.themes[t].percentile;
      score = result.themes[t].score;
      label = measure = labelsFor(manifest, locale).theme(t);
      theme = t;
    } else if (layer.startsWith("indicator:") && scores.indicators[layer.slice(10)]) {
      const id = layer.slice(10);
      lsoa = percentileRank(scores.indicators[id]);
      score = scores.indicators[id];
      hundredths = true;
      const info = manifest.indicators.find((i) => i.id === id);
      label = measure = labelsFor(manifest, locale).indicator(id);
      theme = info?.theme;
    } else {
      lsoa = result.overallPercentile;
      score = result.overall;
      // A layer the pack cannot map (a diagnostic measure, a typo in a link) shows the
      // overall and says so rather than passing itself off as the overall
      label =
        layer === "overall"
          ? t("overall")
          : t("layerUnavailable", { layer: layer.slice(layer.indexOf(":") + 1) });
    }
    // Every theme at 0 is no weighting: the overall is unknown everywhere, and the legend
    // says why instead of the page falling over
    const notice = Object.values(weights?.themes ?? {}).some((w) => w > 0) ? undefined : t("noWeights");
    const { eachNation } = layerReading(manifest, layer);
    // Its score is a rank within the nation already: ranked again among several nations,
    // Cardiff's rent was "better than 5% of areas in England and Wales" where 40% of them
    // are dearer (#335). The base is the area's nation on every setting
    const within = eachNation || state.compare_within === "nation" ? "nation" : state.compare_within === "urban_rural" ? "rucClass" : null;
    // A nation whose data is thinner compares its areas among themselves by default
    // (headline_within in the manifest, #147); the rest keep the build-wide percentile
    const rule = headlineWithin(manifest);
    type Groups = { nation: string[]; rucClass: string[] };
    /** What is left of a build-wide percentile once the base is chosen */
    const placed = (ranks: Float64Array, groups: Groups) =>
      within ? percentileWithin(ranks, groups[within]) : headlinePercentile(ranks, groups.nation, rule);
    /** On the same base, how many of the others an area is level with */
    const standings = (values: Float64Array, groups: Groups) =>
      standingsIn(values, groups[within ?? "nation"], (group) => within !== null || rule[group] === "nation");
    lsoa = placed(lsoa, scores);
    if (!eachNation && state.compare_within === "nation") label = t("withinNation", { label });
    if (!eachNation && state.compare_within === "urban_rural") label = t("withinUrbanRural", { label });
    // A neighbourhood's place is among the neighbourhoods, as on its card. The mean of its small
    // areas' places is another: of Skipton 80, where the card says 90 (#651)
    const around = neighbourhoodsIn(scores);
    const means = neighbourhoodMeans(score, scores, { hundredths });
    const places = placed(percentileRank(means), around);
    const msoa = new Map<string, number>();
    around.codes.forEach((code, row) => {
      // Northern Ireland's are small areas, and have the one place of those
      const own = scores.index.get(code);
      const v = own === undefined ? places[row] : lsoa[own];
      if (v === v) msoa.set(code, v);
    });
    const lad = aggregate(lsoa, scores.lad, scores.population);
    const [small, whole] = [standings(score, scores), standings(means, around)];
    const standing = (code: string): Standing | null => {
      const own = scores.index.get(code);
      if (own !== undefined) return small(own);
      if (msoa.has(code)) return whole(around.codes.indexOf(code));
      let [behind, level, people] = [0, 0, 0];
      scores.lad.forEach((council, row) => {
        const of = council === code ? small(row) : null;
        if (!of) return;
        behind += of.behind * scores.population[row];
        level += of.level * scores.population[row];
        people += scores.population[row];
      });
      return people ? { behind: behind / people, level: level / people } : null;
    };
    performance.measure("lix-rank", "lix-rank-start");
    return {
      lsoa,
      score,
      standing: layer.startsWith("indicator:") ? standing : undefined,
      msoa,
      lad,
      result,
      label,
      measure,
      theme,
      nations: nationsWithValues(lsoa, scores.nation, manifest.geography.active),
      notice,
    };
  }, [manifest, scores, result, weights, state.map.layer, state.compare_within, t, locale]);
}
