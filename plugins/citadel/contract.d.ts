/** What became of a sentence sent to the owner: said aloud, said at the open call's next pause, kept for later, not kept, or the engine never said. */
export type TellState = 'spoken' | 'next' | 'waiting' | 'refused' | 'unanswered';

/** One sentence sent to the owner, as the `citadel tell --json` command answers it. */
export type Tell = {
  /** The engine's id for it; empty when it gave none. */
  id: string;
  state: TellState;
  /** Why it waits, was refused or has no answer, in plain words; empty when there is nothing to say. */
  why: string;
};

declare module 'claude-code' {
  interface PluginState {
    citadel: {
      /** Whether a voice card shows the note its message ended with, by the message's row. */
      opened: StateFamily<boolean>;
      /** What the engine last said of a sentence, by the engine's id, where it moved past what the tool's result says. */
      tells: StateFamily<Tell>;
    };
  }
}
