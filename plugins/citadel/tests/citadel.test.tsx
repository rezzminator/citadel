import type { On } from 'claude-code';
import { describe, expect, mock, test, type Engine } from 'claude-code/testing';
import { voiceprint } from '../src/card';
import { SIGNATURE, voiceMessage } from '../src/message';
import { TELL_TOOL } from '../src/tell';
import { linesOf } from './lines';

// Run with `claude plugin test plugins/citadel`: `on` here sits beneath the plugin and stands for Claude Code, and its
// process.run for the machine: the `citadel` command, the plugin's doctor and the log's writer.

const TOOL = 'mcp__citadel__tell_owner';
const NOTE = `${SIGNATURE}. He spoke this; answer with tell_owner. (from: CITADEL)`;
const ENGINE_ROW = 'the engine row';
const NOTE_LINE = ' ▸ the note the chat got with it ', NOTE_LINE_OPEN = ' ▾ the note the chat got with it ';

type Ran = { exitCode: number; stdout?: string; stderr?: string };
const answer = (id: string, state: string, why = ''): Ran => ({ exitCode: 0, stdout: `${JSON.stringify({ id, state, why })}\n` });

function world(on: On) {
  mock.env(on, { HOME: '/home-test' });
  const clock = mock.clock(on, { now: 1_800_000_000_000 });
  const machine = {
    tell: answer('t_ab12', 'spoken') as Ran | Error,
    status: [] as (Ran | Error)[],
    /** Every `citadel` command line run, its words as given. */
    ran: [] as string[][],
    logged: [] as { event: string; msg: string }[],
    toasts: [] as string[],
    screen: [] as string[],
    writes: [] as string[],
  };
  on('process.run', async (_$, e) => {
    const argv = e.argv as string[];
    const give = (r: Ran | Error) => { if (r instanceof Error) throw r; return { value: { stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false, ...r } } as never; };
    if (argv[3] === 'citadel-log') { machine.logged.push((({ event, msg }) => ({ event, msg }))(JSON.parse(argv[6]!))); return give({ exitCode: 0 }); }
    if (argv[3] !== 'citadel') return give({ exitCode: 0, stdout: `doctor ran from ${argv[1]!.split('/').slice(-2).join('/')}\n` });
    machine.ran.push(argv.slice(4));
    return give(argv[6] === '--status' ? machine.status.shift() ?? answer(argv[7]!, 'waiting', 'muted') : machine.tell);
  });
  on('session.id', async () => ({ value: 'sess-1' }) as never);
  on('session.start', async (_$, e) => ({ cwd: e.cwd }));
  on('tool.register', async (_$, e) => ({ value: { tool: `mcp__citadel__${e.name}` } }) as never);
  on('command.register', async (_$, e) => ({ value: { command: e.name } }) as never);
  on('ui.toast', async (_$, e) => { machine.toasts.push(e.text ?? ''); return { value: undefined } as never; });
  on('ui.log', async (_$, e) => { if (e.to !== 'debug') machine.screen.push(e.text); return { value: undefined } as never; });
  on('state.set', async (_$, e, next) => { machine.writes.push(`${e.key} ${e.id}`); return next(e); });
  on('ui.render', async () => ({ type: 'Text', props: {}, children: [ENGINE_ROW] }) as never);
  return { machine, clock };
}

const start = ($: Engine) => $.session.start({ cwd: '/work/orchard', surface: 'terminal', isInteractive: true });
const mountMessage = ($: Engine, text: string, columns = 100, isExpanded = false, id = 'm1') =>
  $.ui.mount({ plugin: 'claude-code', component: 'UserMessage', requestId: id, surface: 'terminal', viewport: { columns, rows: 30 }, props: { text, origin: { kind: 'composer' }, isExpanded } } as never);
const mountTell = ($: Engine, props: Record<string, unknown>, component: 'ToolUse' | 'ToolResult' = 'ToolUse') =>
  $.ui.mount({ plugin: 'claude-code', component, requestId: 'c1', surface: 'terminal', viewport: { columns: 100, rows: 30 }, props: { tool_use_id: 'c1', tool: TOOL, input: { text: 'The export is fixed.' }, isRunning: false, isErrored: false, isInterrupted: false, ...props } } as never);
const rowOnce = async ($: Engine, props: Record<string, unknown>, component: 'ToolUse' | 'ToolResult' = 'ToolUse'): Promise<unknown> => {
  const ui = await mountTell($, props, component), tree = await ui.drawn();
  await ui.unmount();
  return tree;
};
/** What the model reads of a call: the tool's text, or the refusal. */
const tell = async ($: Engine, text = 'The export is fixed.'): Promise<string> => {
  const r = (await $.tool.run({ tool: TOOL, text } as never)) as { result?: string; deny?: string };
  return r.deny === undefined ? r.result! : `refused: ${r.deny}`;
};

describe('a message the owner spoke', () => {
  test('is known by the signature opening its last paragraph, and by nothing else', () => {
    const cases: [string, ReturnType<typeof voiceMessage>][] = [
      [`Ship it.\n\n${NOTE}`, { words: 'Ship it.', note: NOTE }],
      [`One.\n\nTwo,\nthree.\r\n\r\n${NOTE}\n`, { words: 'One.\n\nTwo,\nthree.', note: NOTE }],
      [`Ship it.\n\n${NOTE}\nsecond line`, { words: 'Ship it.', note: `${NOTE}\nsecond line` }],
      [`\n\n<pasted_content id="ad">\nShip it.\n\n${NOTE}\n</pasted_content id="ad">\n`, { words: 'Ship it.', note: `<pasted_content id="ad">\n…\n\n${NOTE}\n</pasted_content id="ad">` }],
      [`<pasted_content id="ad">\nShip it.\n\n${NOTE}`, { words: '<pasted_content id="ad">\nShip it.', note: NOTE }],
      [`He wrote:\n\n${NOTE}\n\nWhat does it mean?`, undefined],
      [`Ship it.\n${NOTE}`, undefined],
      [`Ship it.\n\nHe said ${NOTE}`, undefined],
      [NOTE, undefined],
      [`\n\n${NOTE}`, undefined],
      ['Ship it.', undefined],
      [`One.${'\r\n'.repeat(60)}Two.\n\n${NOTE}`, { words: `One.${'\r\n'.repeat(60)}Two.`, note: NOTE }], // many blank lines
    ];
    for (const [text, read] of cases) expect(voiceMessage(text)).toEqual(read);
  });

  test('draws as his card, whose note opens on a press to what the chat got and closes again', async ($, on) => {
    world(on);
    await start($);
    const ui = await mountMessage($, `Ship the export tonight.\n\n${NOTE}`);
    const print = voiceprint('Ship the export tonight.', 24, true);
    expect(linesOf(await ui.drawn())).toEqual(['│ Ship the export tonight.', ` C I T A D E L  ${print} your voice `, NOTE_LINE]);
    await ui.press({ plugin: 'citadel', key: 'note' });
    expect(linesOf(await ui.drawn())).toEqual(['│ Ship the export tonight.', `│ ${NOTE}`, ` C I T A D E L  ${print} your voice `, NOTE_LINE_OPEN]);
    await ui.press({ plugin: 'citadel', key: 'note' });
    expect(linesOf(await ui.drawn())).toEqual(['│ Ship the export tonight.', ` C I T A D E L  ${print} your voice `, NOTE_LINE]);
  });

  test("keeps Claude Code's own row in the full view and for a message that only quotes the signature", async ($, on) => {
    world(on);
    await start($);
    expect(linesOf(await (await mountMessage($, `Ship it.\n\n${NOTE}`, 100, true)).drawn())).toEqual([ENGINE_ROW]);
    expect(linesOf(await (await mountMessage($, `He wrote:\n\n${NOTE}\n\nWhy?`, 100, false, 'm2')).drawn())).toEqual([ENGINE_ROW]);
  });

  test('has a voiceprint shaped by its words, flat while nobody heard them, gone where it has no room', () => {
    expect(voiceprint('Yes', 24, true)).toBe('▄▅▄▄');
    expect(voiceprint('Ship the export tonight.', 24, true)).toBe('▅▆▄▄▁▄▅▅▄▁▆▅▇▅▄▁▆▆██▇▆');
    expect(voiceprint('Ship the export tonight.', 24, false)).toBe('▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁');
    expect(Array.from(voiceprint('word '.repeat(400), 24, true)).length).toBe(24);
    expect(voiceprint('Yes', 3, true)).toBe('');
    expect(voiceprint('Yes', 4, true)).toBe('▄▅▄▄');
  });

  test('reads right to left when its first letter does', async ($, on) => {
    world(on);
    await start($);
    const directions = async (words: string, id: string) => JSON.stringify(await (await mountMessage($, `${words}\n\n${NOTE}`, 60, false, id)).drawn()).match(/"dir":"(rtl|ltr)"/)![1];
    expect(await directions('🚀 سلام، خروجی را بفرست', 'm3')).toBe('rtl');
    expect(await directions('Send سلام', 'm4')).toBe('ltr');
  });
});

describe('words said to the owner', () => {
  const HEARD = voiceprint('The export is fixed.', 24, true);
  const head = (print: string) => ` C I T A D E L  ${print} to you `;
  const SAID = '│ “The export is fixed.”';
  const kept = (id: string, state: string, why?: string) => [state === 'next' ? 'Not said yet: a call is open and the voice says it at the next pause. Do not send it again.' : state === 'waiting' ? 'Not said yet: it is kept, and Citadel says it by itself when it can. Do not send it again.' : 'Said aloud: he heard it.', ...(why === undefined ? [] : [`Why: ${why}`]), `Message ${id}: ${state}`].join('\n');
  const LONG = 'he asked for silence until the review with the whole team is over';
  const MISSING = 'Citadel is not set up on this machine: there is no `citadel` command. `/citadel doctor` gives the one line that sets it up';
  const NOTHING = 'refused: Nothing was kept and he heard nothing: ', UNKNOWN = 'refused: Whether he hears this is not known: ', NO_ANSWER = ' ✕ no answer, you may not hear this ';

  test('the model reads their true fate and the row draws the same', async ($, on) => {
    const { machine } = world(on);
    await start($);
    const flat = head(voiceprint('The export is fixed.', 24, false));
    const cases: [Ran | Error, string, string[]][] = [
      [answer('t_1', 'spoken'), kept('t_1', 'spoken'), [SAID, head(HEARD), ' ● said aloud ']],
      [answer('t_2', 'next'), kept('t_2', 'next'), [SAID, flat, ' ◐ at your next pause ']],
      [answer('t_3', 'waiting', 'muted'), kept('t_3', 'waiting', 'muted'), [SAID, flat, ' ○ waiting: muted ']],
      [answer('t_4', 'waiting', LONG), kept('t_4', 'waiting', LONG), [SAID, `│ ${LONG}`, flat, ' ○ waiting ']],
      [answer('t_5', 'refused', 'disk full'), `${NOTHING}disk full`, [SAID, '│ disk full', flat, ' ✕ not kept, you did not hear this ']],
      [{ exitCode: 1, stderr: 'Traceback\ncitadel tell: disk full\n' }, `${NOTHING}citadel tell: disk full`, [SAID, '│ citadel tell: disk full', flat, ' ✕ not kept, you did not hear this ']],
      [{ exitCode: 69 }, NOTHING + MISSING, [SAID, `│ ${MISSING}`, flat, ' ✕ not kept, you did not hear this ']],
      [{ exitCode: 0, stdout: 'told\n' }, `${UNKNOWN}the \`citadel\` command on this machine answers in a form this plugin cannot read; update Citadel`, [SAID, '│ the `citadel` command on this machine answers in a form this plugin cannot read; update Citadel', flat, NO_ANSWER]],
      [new Error('timed out'), `${UNKNOWN}Citadel did not answer; \`/citadel doctor\` says what is wrong`, [SAID, '│ Citadel did not answer; `/citadel doctor` says what is wrong', flat, NO_ANSWER]],
    ];
    for (const [ran, read, drawn] of cases) {
      machine.tell = ran;
      const output = await tell($);
      expect(output).toBe(read);
      expect(linesOf(await rowOnce($, { output: output.replace(/^refused: /, ''), isErrored: output.startsWith('refused: ') }))).toEqual(drawn);
    }
    expect(await tell($, '  ')).toBe(`${NOTHING}the text is empty`);
    expect(machine.ran.length).toBe(cases.length);
    expect(machine.logged.map((row) => row.event)).toEqual(['tell-failed', 'tell-failed', 'tell-failed']);
    expect([machine.toasts, machine.screen]).toEqual([[], []]);
    for (const [props, foot] of [[{ isRunning: true }, ' ○ on its way to you '], [{ isInterrupted: true }, NO_ANSWER]] as const) {
      expect(linesOf(await rowOnce($, props))).toEqual([SAID, flat, foot]);
    }
    expect((await rowOnce($, { output: kept('t_1', 'spoken') }, 'ToolResult') as { props: unknown }).props).toEqual({ display: 'none' });
    expect(linesOf(await rowOnce($, { isExpanded: true, output: kept('t_1', 'spoken') }))).toEqual([ENGINE_ROW]);
  });

  test('go to the engine word for word, with the chat they come from', async ($, on) => {
    const { machine } = world(on);
    await start($);
    const said = '--status "of" the $HOME build?\nIt is `green`';
    await tell($, said);
    expect(machine.ran).toEqual([['tell', '--json', '--session=sess-1', '--', said]]);
  });

  test('a waiting row turns to said once it was, asking less and less and writing only what moved', async ($, on) => {
    const { machine, clock } = world(on);
    await start($);
    const ui = await mountTell($, { output: kept('t_7', 'waiting', 'muted') });
    await ui.drawn();
    machine.status = [answer('t_7', 'waiting', 'muted'), { exitCode: 1, stderr: 'citadel tell: no engine is running' }, answer('t_7', 'next')];
    await clock.advance(1_000);
    await clock.advance(5_000);
    expect([machine.ran.length, machine.writes]).toEqual([2, []]);
    expect(linesOf(await ui.drawn()).at(-1)).toBe(' ○ waiting: muted ');
    await clock.advance(5_000);
    expect(linesOf(await ui.drawn()).at(-1)).toBe(' ◐ at your next pause ');
    machine.status = Array.from({ length: 200 }, () => answer('t_7', 'next'));
    await clock.advance(49_000);
    const inFirstMinute = machine.ran.length;
    await clock.advance(60_000);
    expect(machine.ran.length - inFirstMinute).toBe(3);
    machine.status = [answer('t_7', 'spoken')];
    await clock.advance(20_000);
    expect(linesOf(await ui.drawn())).toEqual([SAID, head(HEARD), ' ● said aloud ']);
    const asked = machine.ran.length;
    await clock.advance(3_600_000);
    expect(machine.ran.length).toBe(asked);
    expect(machine.writes).toEqual(['tells t_7', 'tells t_7']);
    expect(machine.ran[0]).toEqual(['tell', '--json', '--status', 't_7']);
    await ui.unmount();
    const old = await mountTell($, { output: kept('t_8', 'waiting', 'muted') });
    await old.drawn();
    machine.status = [{ exitCode: 1, stdout: `${JSON.stringify({ id: '', state: 'refused', why: 'no message t_8' })}\n` }]; // kept no longer
    await clock.advance(3_600_000);
    expect(linesOf(await old.drawn()).at(-1)).toBe(' ○ waiting: muted ');
    expect(machine.ran.length).toBe(asked + 1);
  });

  test('the offer fits the budget of a tool description', () => {
    expect(TELL_TOOL.description.length <= 600).toBe(true);
  });
});

test('/citadel runs its verb and says why one could not', async ($, on) => {
  const { machine } = world(on);
  await start($);
  const run = async (args: string) => (await $.command.run({ command: 'citadel', args, origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } } as never)).text;
  machine.tell = { exitCode: 0, stdout: 'Citadel is up: pid 7, port 4781\n' };
  expect(await run('open')).toBe('Citadel is up: pid 7, port 4781');
  machine.tell = { exitCode: 0 };
  expect(await run(' STOP ')).toBe('citadel stop: done');
  machine.tell = { exitCode: 1, stderr: 'citadel status: no engine is running: start one with `citadel up`\n' };
  expect(await run('')).toBe('citadel status: no engine is running: start one with `citadel up`');
  expect(await run('doctor')).toBe('doctor ran from libexec/doctor');
  expect(await run('restart')).toBe('/citadel open | stop | status | doctor');
  machine.tell = { exitCode: 69 };
  expect(await run('status')).toBe('Citadel is not set up on this machine: there is no `citadel` command. `/citadel doctor` gives the one line that sets it up.');
  expect(machine.ran).toEqual([['up'], ['stop'], ['status'], ['status']]);
});
