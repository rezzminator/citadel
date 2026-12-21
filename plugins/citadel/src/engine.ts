// The one door to the `citadel` command, wherever this plugin's folder was copied to: PATH first, then the folder the
// setup links it into. A shell looks it up because a window started outside a terminal has neither on its PATH.

/** The exit code that means there is no `citadel` command; the command itself never answers it. */
export const MISSING_CODE = 69;
export const MISSING = 'Citadel is not set up on this machine: there is no `citadel` command. `/citadel doctor` gives the one line that sets it up';

const LOOKUP = `PATH="$PATH:$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin"; command -v citadel >/dev/null 2>&1 || exit ${MISSING_CODE}; exec citadel "$@"`;

export const engineArgv = (args: readonly string[]): string[] => ['/bin/sh', '-c', LOOKUP, 'citadel', ...args];

/** Appends one row to a level's file of the plugin's log. shortcut: no rotation, only failures are written and each once a chat; add it when a row is written per call. */
export const logArgv = (folder: string, level: string, row: string): string[] => ['/bin/sh', '-c', 'mkdir -p "$1" && printf "%s\\n" "$3" >> "$1/$2.jsonl"', 'citadel-log', folder, level, row];

/** The plugin's log folder: under PLUGIN_LOG_DIR where set, else beside Citadel's own state; undefined without a home. */
export function logFolder(root: string | undefined, home: string | undefined): string | undefined {
  if (root) return `${root.replace(/\/$/, '')}/citadel`;
  return home ? `${home}/.local/state/citadel/logs` : undefined;
}
