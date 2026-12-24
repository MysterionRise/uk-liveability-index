// A routing key (a letter and two digits, or Dublin's D6W) with or without the four
// characters of one address after it. "D6" too, as Dublin's districts are still written:
// Britain has no postcode area D
const EIRCODE = /^(?:[A-Z]\d\d|D6W)(?: ?[A-Z0-9]{4})?$|^D\d$/i;

/** Whether a search looks like an Irish Eircode, which no open data can place. Some British
 * districts have the shape of a routing key ("E14"): ask only when a search found nothing. */
export function looksLikeEircode(text: string): boolean {
  return EIRCODE.test(text.trim());
}
