/** Naming the weighting a result was scored on (pure; the hook that binds it to the
 * page's language and active profile is in labels.ts). */

const ADJUSTED = " (adjusted)";

/** The preset under a result's weighting, and whether its weights were changed. */
export function presetOf(preset: string): { base: string; adjusted: boolean } {
  return preset.endsWith(ADJUSTED)
    ? { base: preset.slice(0, -ADJUSTED.length), adjusted: true }
    : { base: preset, adjusted: false };
}

/** A preset's label for the name the API returns ("balanced (adjusted)" when the weights
 * were changed). With the active profile given, a result scored on the profile's base
 * preset is named after the profile instead. */
export function presetLabel(
  presetName: (id: string) => string,
  preset: string,
  adjusted: string,
  profile?: { name: string; preset: string } | null,
): string {
  const { base, adjusted: changed } = presetOf(preset);
  if (profile && profile.preset === base) return profile.name;
  return !changed ? presetName(base) : `${presetName(base)} ${adjusted}`;
}
