/** Collapse long pastes into `[Text#N]` tokens in the composer.
 *
 *  The full text lives in a module-level map keyed by the token number; the
 *  token itself is ordinary textarea text, so editing it away simply breaks
 *  the link, and the freed number is reused by the next registration whose
 *  current text no longer contains it. Expansion is a single pass, so a
 *  pasted text that itself contains a token literal is never re-scanned.
 */

const pastes = new Map<number, string>();

const env = process.env.NOVA_COLLAPSE_PASTE;
const enabled =
    env === undefined || (env !== "0" && env.toLowerCase() !== "false");

/** Whether long-paste collapsing is on (`NOVA_COLLAPSE_PASTE=0|false` turns it off). */
export function pasteCollapseEnabled(): boolean {
    return enabled;
}

/** Allocate the lowest `[Text#N]` not present in *currentValue* and remember *text*. */
export function registerPaste(text: string, currentValue: string): string {
    let n = 1;
    while (currentValue.includes(`[Text#${n}]`)) n += 1;
    pastes.set(n, text);
    return `[Text#${n}]`;
}

/** Replace every registered token in *text* with its pasted original, in one pass. */
export function expandPastes(text: string): string {
    return text.replace(/\[Text#(\d+)\]/g, (token, num: string) => {
        const original = pastes.get(Number(num));
        return original === undefined ? token : original;
    });
}

/** Forget every registered paste. Tests only; the app never clears. */
export function clearPastes(): void {
    pastes.clear();
}

/** Length above which a paste collapses to a token instead of filling the composer. */
export const PASTE_COLLAPSE_THRESHOLD = 300;

/**
 * What to insert for a pasted *text*: a token when it is over the threshold
 * and collapsing is on, otherwise the text with CRLF normalised to LF.
 */
export function insertionForPaste(text: string, currentValue: string): string {
    const normalized = text.replace(/\r\n?/g, "\n");
    if (!enabled || text.length <= PASTE_COLLAPSE_THRESHOLD) {
        return normalized;
    }
    return registerPaste(normalized, currentValue);
}
