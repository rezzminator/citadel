// A message Citadel sent: the owner's words, a blank line, then the signature as the last paragraph. Claude Code marks a
// long one, which reaches the prompt as a paste, with a tag before and after the whole of it.

/** How the signature opens: the one mark a message is known by. */
export const SIGNATURE = "— Citadel, the owner's voice command center";

export type VoiceMessage = { /** What he said, verbatim. */ words: string; /** All the chat got beside the words, verbatim; a paste's tags with `…` where the words stand. */ note: string };

const LAST_PARAGRAPH = /^([\s\S]*?\S)[^\S\r\n]*\r?\n(?:[^\S\r\n]*\r?\n)+[^\S\r\n]*(\S[^\n]*(?:\n[^\S\n]*\S[^\n]*)*)\s*$/;
const PASTE = /^\s*(<pasted_content id="([^"]*)">)\n([\s\S]*)$/;

/** The message's two parts; undefined for any text whose last paragraph is no signature or that says nothing before it. */
export function voiceMessage(text: string): VoiceMessage | undefined {
  if (!text.includes(SIGNATURE)) return undefined;
  const [, before, last] = LAST_PARAGRAPH.exec(text) ?? [];
  if (before === undefined || last === undefined || !last.startsWith(SIGNATURE)) return undefined;
  const note = last.trimEnd(), [, tag, id, pasted] = PASTE.exec(before) ?? [];
  return tag !== undefined && pasted !== undefined && pasted.trim() !== '' && note.endsWith(`\n</pasted_content id="${id}">`) ? { words: pasted, note: `${tag}\n…\n\n${note}` } : { words: before, note };
}
