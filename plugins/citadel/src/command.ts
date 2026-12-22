// `/citadel`: four verbs over the `citadel` command and this plugin's doctor.

export const COMMAND_SPEC = { name: 'citadel', description: 'Open or stop Citadel, your voice command center, see its state, or find what is missing', argumentHint: '[open|stop|status|doctor]', immediate: true } as const;

/** Each verb's words for the `citadel` command and how long it may take; opening builds the page the first time. `doctor` runs the plugin's own script. */
export const VERBS = {
  open: { args: ['up'], timeoutMs: 300_000 },
  stop: { args: ['stop'], timeoutMs: 60_000 },
  status: { args: ['status'], timeoutMs: 60_000 },
  doctor: { args: [], timeoutMs: 60_000 },
} as const satisfies Record<string, { args: readonly string[]; timeoutMs: number }>;

export type Verb = keyof typeof VERBS;

/** The verb typed, `status` when none; undefined for any other word. */
export function verbOf(args: string): Verb | undefined {
  const word = args.trim().toLowerCase() || 'status';
  return Object.hasOwn(VERBS, word) ? (word as Verb) : undefined;
}

export const USAGE = '/citadel open | stop | status | doctor';
