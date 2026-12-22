// The tool that speaks to the owner: its offer, the command behind it, what the command's answer means to the model and
// to the row, and when a sentence still unsaid is asked about again.

import type { Tell, TellState } from '../contract';

export const TELL_TOOL = {
  name: 'tell_owner',
  description:
    'Speaks to the owner aloud — answer a message that ends with the Citadel signature, or reach him away from this screen with a result, a blocker or a question only he can settle. For him alone: words for another chat or agent → your chat tool; progress → your written reply. Example: {"text": "The export is fixed. Shall I ship it?"}. Returns whether he heard it, or that it is kept and why it waits: Citadel says it later by itself, so never send it twice. An error says whether anything was kept.',
  isDeferred: false,
  inputSchema: {
    type: 'object',
    properties: { text: { type: 'string', description: 'What he hears, in the language he spoke: one to three short spoken sentences, 1500 characters at most, no markdown, code, paths or ids.' } },
    required: ['text'],
    additionalProperties: false,
  },
} as const;

export const TELL_LISTED = 'mcp__citadel__tell_owner';

export type CommandResult = { exitCode: number; stdout: string; stderr: string };

/** The states the command answers. */
const STATES = ['spoken', 'next', 'waiting', 'refused'] as const;
const oneLine = (value: unknown): string => (typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '');
export const refused = (why: string): Tell => ({ id: '', state: 'refused', why });
/** Sent, and nobody can say what became of it: the command never answered, or not in words this plugin reads. */
export const unanswered = (why: string): Tell => ({ id: '', state: 'unanswered', why });

/** The sender's name is left to the command, which knows the chat it runs in; `--` keeps words that open with a dash words. */
export const tellArgs = (session: string, text: string): string[] => ['tell', '--json', `--session=${session}`, '--', text];
export const statusArgs = (id: string): string[] => ['tell', '--json', '--status', id];

/** The command's one JSON object; undefined when it printed none a row could trust. */
function tellParse(stdout: string): Tell | undefined {
  let found: unknown;
  try { found = JSON.parse(stdout); }
  catch { return undefined; } // the caller says what the command printed instead
  if (typeof found !== 'object' || found === null) return undefined;
  const { id, state, why } = found as Record<string, unknown>, known = STATES.find((s) => s === state);
  if (known === undefined) return undefined;
  if (known === 'refused') return refused(oneLine(why) || 'Citadel gave no reason');
  return typeof id === 'string' && /^\w[\w-]*$/.test(id) ? { id, state: known, why: oneLine(why) } : undefined;
}

/** What the command that failed said, in one line. */
export const commandFailure = (r: CommandResult): string => oneLine(r.stderr.trim().split('\n').at(-1)) || oneLine(r.stdout) || `it stopped with code ${r.exitCode} and gave no reason`;

/** What became of a sentence just sent, or of one asked about; an answer that cannot be read is undefined. */
export const tellRead = (r: CommandResult): Tell | undefined => tellParse(r.stdout);

const HEARD: Record<Exclude<TellState, 'refused' | 'unanswered'>, string> = {
  spoken: 'Said aloud: he heard it.',
  next: 'Not said yet: a call is open and the voice says it at the next pause. Do not send it again.',
  waiting: 'Not said yet: it is kept, and Citadel says it by itself when it can. Do not send it again.',
};

/** What the model reads of a kept sentence; `tellOfResult` reads it back, so a chat reopened from disk still knows its rows. */
export function resultText(tell: Tell): string {
  if (tell.state === 'refused' || tell.state === 'unanswered') return `${FAILED[tell.state]}${tell.why}`;
  return [HEARD[tell.state], ...(tell.why === '' ? [] : [`Why: ${tell.why}`]), `Message ${tell.id}: ${tell.state}`].join('\n');
}

/** How the result of a call that did not go through opens, the reason after it. */
const FAILED = { refused: 'Nothing was kept and he heard nothing: ', unanswered: 'Whether he hears this is not known: ' } as const;

/** The sentence's fate as its stored result tells it; a result in no form of ours is of a call that never ran, a refusal in its own words. */
export function tellOfResult(output: string): Tell {
  const kept = /^Message (\w[\w-]*): (spoken|next|waiting)$/m.exec(output);
  if (kept !== null) return { id: kept[1]!, state: kept[2] as TellState, why: /^Why: (.*)$/m.exec(output)?.[1] ?? '' };
  for (const state of ['refused', 'unanswered'] as const) {
    const at = output.indexOf(FAILED[state]);
    if (at !== -1) return { id: '', state, why: oneLine(output.slice(at + FAILED[state].length)) };
  }
  return refused(oneLine(output) || 'the tool failed and gave no reason');
}

export const isOpen = (tell: Tell): boolean => tell.state === 'next' || tell.state === 'waiting';

/** How long until sentences unsaid for `age` milliseconds are asked about again: a pause in a call is seconds away, a muted voice may take hours, and each look starts the command. */
export function askAgainIn(age: number): number {
  return age < 60_000 ? 5_000 : age < 600_000 ? 20_000 : 120_000;
}
