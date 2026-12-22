import type { EngineInterface, Register, RenderElement, Timer } from 'claude-code';
import type { Tell } from '../contract';
import { HIDDEN, messageCard, tellCard, type CardNode } from '../src/card';
import { COMMAND_SPEC, USAGE, VERBS, verbOf, type Verb } from '../src/command';
import { engineArgv, logArgv, logFolder, MISSING, MISSING_CODE } from '../src/engine';
import { voiceMessage } from '../src/message';
import { askAgainIn, commandFailure, isOpen, refused, resultText, statusArgs, TELL_LISTED, TELL_TOOL, tellArgs, tellOfResult, tellRead, unanswered, type CommandResult } from '../src/tell';

// Citadel in a Claude Code chat. Thin adapter: every decision lives in src/.
// - src/message.ts  a message Citadel sent, known by its signature
// - src/card.ts     the one look: the owner's message and the words said back to him
// - src/tell.ts     the tool `tell_owner`: its offer, its answers, when an unsaid sentence is asked about again
// - src/command.ts  /citadel and its verbs
// - src/engine.ts   the door to the `citadel` command, and the log's
// A drawing changes the transcript's rows alone: the stored message and result, the ones the model reads, stay whole, and
// ctrl+o draws Claude Code's own row. Whatever breaks here draws Claude Code's row too, and leaves a line in the log.

/** A row's width while its surface has measured none. */
const FALLBACK_COLUMNS = 100;
/** The command starts a whole program: on a busy machine that alone has taken over half a minute. */
const TELL_TIMEOUT_MS = 90_000;
/** The first look at a sentence a drawn row shows unsaid: a chat reopened from disk catches up at once. */
const FIRST_LOOK_MS = 1_000;

const OPENED = { plugin: 'citadel', key: 'opened' } as const;
const TELLS = { plugin: 'citadel', key: 'tells' } as const;

type State = {
  /** The unsaid sentences the drawn rows show, by the engine's id: since when they are asked about, and what was last known. */
  unsaid: Map<string, { since: number; tell: Tell }>;
  timer: Timer | undefined;
  isAsking: boolean;
  /** The failures already in the log, each once a chat. */
  logged: Set<string>;
};

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error));

/** A failure: one row of the plugin's log, never a line on his screen. */
async function fault(st: State, $: EngineInterface, event: string, where: string, error: unknown): Promise<void> {
  const msg = message(error);
  if (st.logged.has(`${event}: ${msg}`)) return;
  st.logged.add(`${event}: ${msg}`);
  try {
    const folder = logFolder(await $.env.get('PLUGIN_LOG_DIR'), await $.env.get('HOME'));
    const row = { ts: new Date(await $.clock.now()).toISOString(), plugin: 'citadel', level: 'error', event, msg, where: `hooks/citadel.tsx#${where}`, session: await $.session.id() };
    if (folder !== undefined) await $.process.run(logArgv(folder, 'errors', JSON.stringify(row)));
  } catch (failure) {
    $.ui.log(`citadel: ${event}: ${msg}; and the log could not be written: ${message(failure)}`, { to: 'debug' });
  }
}

async function engineRun($: EngineInterface, args: readonly string[], timeoutMs: number): Promise<CommandResult> {
  return $.process.run(engineArgv(args), { timeoutMs });
}

async function tellOwner(st: State, $: EngineInterface, said: string): Promise<Tell> {
  if (said.trim() === '') return refused('the text is empty');
  const ran = await engineRun($, tellArgs(await $.session.id(), said), TELL_TIMEOUT_MS);
  if (ran.exitCode === MISSING_CODE) return refused(MISSING);
  const tell = tellRead(ran);
  if (tell !== undefined && (ran.exitCode === 0 || tell.state === 'refused')) return tell;
  const failed = ran.exitCode === 0 ? unanswered('the `citadel` command on this machine answers in a form this plugin cannot read; update Citadel') : refused(commandFailure(ran));
  await fault(st, $, 'tell-failed', 'tool.run', failed.why);
  return failed;
}

// ---- sentences not said yet: asked about until they are, one timer for all, a state write only for one that moved ------

function track(st: State, $: EngineInterface, tell: Tell, now: number): void {
  if (!isOpen(tell) || st.unsaid.has(tell.id)) return;
  st.unsaid.set(tell.id, { since: now, tell });
  if (!st.isAsking) askIn(st, $, FIRST_LOOK_MS);
}

function askIn(st: State, $: EngineInterface, ms: number): void {
  st.timer?.cancel();
  st.timer = $.clock.after(ms, () => { void askAll(st, $); });
}

async function askAll(st: State, $: EngineInterface): Promise<void> {
  st.isAsking = true;
  for (const [id, held] of st.unsaid) {
    try {
      const ran = await engineRun($, statusArgs(id), TELL_TIMEOUT_MS), now = tellRead(ran);
      if (now === undefined) throw new Error(ran.exitCode === MISSING_CODE ? MISSING : commandFailure(ran));
      if (now.id === '') { st.unsaid.delete(id); continue; } // the engine keeps this id no longer: the row stays as last known
      if (now.state !== held.tell.state || now.why !== held.tell.why) await $.state.set({ ...TELLS, id }, { ...now, id });
      if (isOpen(now)) held.tell = now;
      else st.unsaid.delete(id);
    } catch (error) {
      await fault(st, $, 'status-failed', 'askAll', error); // the row keeps what was last known; the next round asks again
    }
  }
  st.isAsking = false;
  if (st.unsaid.size === 0) return;
  const now = await $.clock.now();
  askIn(st, $, askAgainIn(now - Math.max(...Array.from(st.unsaid.values(), (held) => held.since))));
}

// ---- /citadel --------------------------------------------------------------------------------------------------------

async function commandText($: EngineInterface, verb: Verb): Promise<string> {
  const { args, timeoutMs } = VERBS[verb];
  const ran = verb === 'doctor' ? await $.process.run(['/bin/sh', `${$.plugin.root}/libexec/doctor`], { timeoutMs }) : await engineRun($, args, timeoutMs);
  if (ran.exitCode === MISSING_CODE) return `${MISSING}.`;
  if (ran.exitCode !== 0) return commandFailure(ran);
  return ran.stdout.trim() || ran.stderr.trim() || `citadel ${args.join(' ')}: done`;
}

// ---- drawing ---------------------------------------------------------------------------------------------------------

/** A drawing's plain nodes as the surface's elements; the one button there is runs `press`. */
function drawn(ui: Record<'Box' | 'Text' | 'Button', (props: never) => unknown>, node: CardNode | string, press: () => void): unknown {
  if (typeof node === 'string') return node;
  const children = (node.children ?? []).map((child) => drawn(ui, child, press));
  return ui[node.type]({ ...node.props, ...(children.length === 0 ? {} : { children }), ...(node.type === 'Button' ? { onPress: press } : {}) } as never);
}

/** The text a tool call resolved to: its own string, or the text blocks it came as. */
function outputText(output: unknown): string {
  const content = typeof output === 'object' && output !== null && 'content' in output ? output.content : output;
  if (!Array.isArray(content)) return typeof content === 'string' ? content : '';
  return content.map((block: { text?: unknown }) => (typeof block?.text === 'string' ? block.text : '')).join('\n');
}

export const register: Register = (on) => {
  const st: State = { unsaid: new Map(), timer: undefined, isAsking: false, logged: new Set() };

  on('session.start', async ($, e, next) => {
    try { await $.tool.register(TELL_TOOL); }
    catch (error) { await fault(st, $, 'tool-register-failed', 'session.start', error); }
    try { await $.command.register(COMMAND_SPEC); }
    catch (error) { await fault(st, $, 'command-register-failed', 'session.start', error); }
    return next(e);
  });

  on('tool.run', { tool: TELL_LISTED }, async ($, e) => {
    const tell = await tellOwner(st, $, String((e as { text?: unknown }).text ?? ''));
    const text = resultText(tell);
    if (tell.id === '') return { deny: text };
    return { result: text, content: [{ type: 'text', text }] };
  }).catch(async ($, e, next) => {
    await fault(st, $, 'tell-failed', 'tool.run', next.error);
    return { deny: resultText(unanswered('Citadel did not answer; `/citadel doctor` says what is wrong')) };
  });

  on('command.run', { command: COMMAND_SPEC.name }, async ($, e) => {
    const verb = verbOf(e.args);
    return { text: verb === undefined ? USAGE : await commandText($, verb), isTextDisplayOnly: true };
  }).catch(async ($, e, next) => {
    await fault(st, $, 'command-failed', 'command.run', next.error);
    return { text: 'Citadel did not answer in time. /citadel doctor says what is missing.', isTextDisplayOnly: true };
  });

  on('ui.render', { component: 'UserMessage' }, async ($, e, next) => {
    const said = e.surface !== 'terminal' || e.props.isExpanded ? undefined : voiceMessage(e.props.text);
    if (said === undefined) return next(e);
    const id = e.requestId, { value: isShown = false } = await $.state.get({ ...OPENED, id });
    return drawn($.ui.resolve(e), messageCard(said, e.viewport?.columns ?? FALLBACK_COLUMNS, isShown), () => { void $.state.set({ ...OPENED, id }, !isShown); }) as RenderElement;
  }).catch(async ($, e, next) => (await fault(st, $, 'draw-failed', 'UserMessage', next.error), next(e)));

  on('ui.render', { component: 'ToolUse' }, async ($, e, next) => {
    const p = e.props;
    if (e.surface !== 'terminal' || p.tool !== TELL_LISTED || p.isExpanded === true) return next(e);
    const said = String((p.input as { text?: unknown } | undefined)?.text ?? '');
    let tell: Tell | 'sending' = p.isInterrupted ? unanswered('') : 'sending';
    if (!p.isInterrupted && !p.isRunning) {
      const stored = tellOfResult(outputText(p.output));
      tell = (stored.id === '' ? undefined : (await $.state.get({ ...TELLS, id: stored.id })).value) ?? stored;
      track(st, $, tell, await $.clock.now());
    }
    return drawn($.ui.resolve(e), tellCard(said, tell, e.viewport?.columns ?? FALLBACK_COLUMNS), () => {}) as RenderElement;
  }).catch(async ($, e, next) => (await fault(st, $, 'draw-failed', 'ToolUse', next.error), next(e)));

  // The card says the result already.
  on('ui.render', { component: 'ToolResult' }, ($, e, next) => {
    const p = e.props;
    return e.surface !== 'terminal' || p.tool !== TELL_LISTED || p.isExpanded === true ? next(e) : (drawn($.ui.resolve(e), HIDDEN, () => {}) as RenderElement);
  }).catch(async ($, e, next) => (await fault(st, $, 'draw-failed', 'ToolResult', next.error), next(e)));
};
