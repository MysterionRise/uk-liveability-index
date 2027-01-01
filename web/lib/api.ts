/** REST calls to the Python API (things the page fetches directly, not via the assistant). */
import { API_URL } from "./config";
import type { AreaProfile, Comparison, Condition, FoundPlace, WeightProfile } from "./contracts.gen";

/** An error reply from the API, with the status so callers can tell "busy" (429) apart. */
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Whether a reply is what was asked for, by a field or two that every such reply has. */
type Check = (body: Record<string, unknown>) => boolean;

async function request<T>(path: string, check: Check, init: RequestInit = {}, params?: URLSearchParams): Promise<T> {
  const qs = params && params.size ? `?${params}` : "";
  const res = await fetch(`${API_URL}/api/v1${path}${qs}`, init);
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(errorText(body?.detail) ?? `HTTP ${res.status}`, res.status);
  // "OK" is no promise of an answer: a proxy, a sign-in page of a Wi-Fi network or a broken
  // stream says it too, with nothing in the body that the page can draw (#365)
  if (!body || typeof body !== "object" || !check(body)) throw new ApiError(`HTTP ${res.status}, unreadable`, res.status);
  return body as T;
}

/** The API's error detail as text (a validation error is a list of {loc, msg}). */
function errorText(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? `${(d as { loc?: unknown[] }).loc?.slice(-1)[0] ?? ""}: ${(d as { msg: string }).msg}` : String(d)))
      .join("; ");
  return detail == null ? undefined : JSON.stringify(detail);
}

function query(params: Record<string, string | undefined>, repeated: [string, string][] = []): URLSearchParams {
  const qs = new URLSearchParams(repeated);
  for (const [k, v] of Object.entries(params)) if (v !== undefined) qs.set(k, v);
  return qs;
}

const get = <T>(path: string, check: Check, params: Record<string, string | undefined> = {}, repeated: [string, string][] = []) =>
  request<T>(path, check, {}, query(params, repeated));

const post = <T>(path: string, check: Check, body: unknown) =>
  request<T>(path, check, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

/** A weights map as the API's JSON query parameter, or nothing when it is empty. */
const weightsParam = (weights?: Record<string, number>) =>
  weights && Object.keys(weights).length ? JSON.stringify(weights) : undefined;

/** `locale` (en, cy, gd, ga) picks the language of the area names in the answer. The
 * sliders' weights and the profile's multipliers make the card score and read
 * "(adjusted)" like the map. */
export const fetchProfile = (
  ref: string,
  preset?: string,
  locale?: string,
  themeWeights?: Record<string, number>,
  indicatorWeights?: Record<string, number>,
  /** Of a neighbourhood, the id of the place that it was opened for */
  place?: string,
) =>
  get<AreaProfile>(`/areas/${encodeURIComponent(ref)}`, (b) => typeof b.lsoa21cd === "string" && Array.isArray(b.themes), {
    preset,
    locale,
    theme_weights: weightsParam(themeWeights),
    indicator_weights: weightsParam(indicatorWeights),
    place,
  });

/** `locale` picks the language of the names and councils in the results (#187). */
export const searchPlaces = (q: string, locale?: string) => get<FoundPlace[]>("/search", Array.isArray, { q, limit: "6", locale });

/** `measures`: up to eight that the comparison is to have besides the usual ones. */
export const compareAreas = (
  codes: string[],
  preset?: string,
  locale?: string,
  themeWeights?: Record<string, number>,
  indicatorWeights?: Record<string, number>,
  measures: string[] = [],
) =>
  get<Comparison>(
    "/compare",
    (b) => Array.isArray(b.areas),
    { preset, locale, theme_weights: weightsParam(themeWeights), indicator_weights: weightsParam(indicatorWeights) },
    [...codes.map((c): [string, string] => ["areas", c]), ...measures.map((m): [string, string] => ["measures", m])],
  );

/** A named weighting from a description of the user, in the interface language
 * (next-intl's "cy-GB" becomes the API's "cy"). */
export const generateProfile = (description: string, locale: string) =>
  post<WeightProfile>("/profile", (b) => Boolean(b.name) && typeof b.name === "string", { description, locale: locale.split("-")[0] });

/** The budget in a description of the user, read without a model. */
export const budgetIn = (description: string) => post<Condition[]>("/profile/budget", Array.isArray, { description });

export const runSql = (query: string) =>
  post<{ columns: string[]; rows: unknown[][]; truncated: boolean }>("/sql", (b) => Array.isArray(b.columns) && Array.isArray(b.rows), { query });

/** What the API says of its assistant. `recorded`: it replays recordings rather than ask a
 * model, for want of a working model key (`recorded_only`) or in the offline demo (the
 * "replay" model). `turns`: how many questions a conversation may have. Neither when the API
 * cannot say. */
export const assistantStatus = (): Promise<{ recorded: boolean; turns: number | null }> =>
  fetch(`${API_URL}/health`)
    .then((res) => res.json())
    .then((health) => ({
      recorded: Boolean(health?.assistant?.recorded_only) || health?.assistant?.model === "replay",
      turns: Number(health?.assistant?.limits?.session_turns) || null,
    }))
    .catch(() => ({ recorded: false, turns: null }));
