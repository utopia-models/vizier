// The laptop Prompter's transport rules (UTO-13841), pure so node tests load them: cues, speed, text size, the 3-2-1 countdown and the transport hotkeys.
// Copied from Teleprompter Pro (play/pause, cue points, speed, text size, mirror, keyboard remote) and PromptSmart (labelled remote controls).
// A cue is one script line. Play steps the cue forward on a timer; nothing else moves the script but his keys, buttons or (optionally) his voice.

export const SPEED_MIN = 0.5, SPEED_MAX = 3, SPEED_STEP = 0.1;
export const FONT_MIN = 24, FONT_MAX = 96, FONT_STEP = 4;
export const BASE_CUE_MS = 4000;   // one cue (line) at 1.0x

const round1 = (n: number) => Math.round(n * 10) / 10;
export const stepSpeed = (s: number, d: 1 | -1) => round1(Math.max(SPEED_MIN, Math.min(SPEED_MAX, s + d * SPEED_STEP)));
export const stepFont = (f: number, d: 1 | -1) => Math.max(FONT_MIN, Math.min(FONT_MAX, f + d * FONT_STEP));
export const speedLabel = (s: number) => `Speed ${s.toFixed(1)}×`;
export const fontLabel = (f: number) => `Text ${f} px`;
/** Milliseconds one cue stays lit while playing at this speed. */
export const cueMs = (speed: number) => Math.round(BASE_CUE_MS / Math.max(SPEED_MIN, speed));
/** "Cue 3 of 12" (1-based); "No script" when there is none. */
export const cueLabel = (cur: number, n: number) => (n > 0 ? `Cue ${Math.min(Math.max(0, cur), n - 1) + 1} of ${n}` : "No script");

export type Act = "play" | "prev" | "next" | "speedUp" | "speedDown" | "textUp" | "textDown" | "mirror";
/** Hotkeys beside the arrows (those are in prompterKeys.ts): Space play/pause, [ ] speed, - + text size, M mirror. A chord is never ours. */
export function transportKey(key: string, mods: { ctrl?: boolean; alt?: boolean; meta?: boolean } = {}): Act | null {
  if (mods.ctrl || mods.alt || mods.meta) return null;
  switch (key) {
    case " ": return "play";
    case "[": return "speedDown";
    case "]": return "speedUp";
    case "-": case "_": return "textDown";
    case "=": case "+": return "textUp";
    case "m": case "M": return "mirror";
    default: return null;
  }
}
/** The hotkey shown beside each control (the tooltip text). */
export const HOTKEY: Record<Act, string> = { play: "Space", prev: "Up", next: "Down", speedDown: "[", speedUp: "]", textDown: "-", textUp: "+", mirror: "M" };

/** The 3-2-1 before a take: count shows 3, 2, 1, then play starts. Returns the next count (0 = go). */
export const nextCount = (c: number) => (c <= 1 ? 0 : c - 1);

/** Playing moves the cue on by one; at the last cue it stops (playing=false) and holds. */
export function advance(cur: number, n: number): { cur: number; playing: boolean } {
  if (n <= 0) return { cur: 0, playing: false };
  return cur >= n - 1 ? { cur: n - 1, playing: false } : { cur: cur + 1, playing: true };
}
