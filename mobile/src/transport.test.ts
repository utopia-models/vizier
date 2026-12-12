import test from "node:test";
import assert from "node:assert/strict";
import { advance, cueLabel, cueMs, fontLabel, nextCount, speedLabel, stepFont, stepSpeed, transportKey } from "./transport.ts";

test("cue label counts from 1 and never leaves the script", () => {
  assert.equal(cueLabel(2, 12), "Cue 3 of 12");
  assert.equal(cueLabel(99, 12), "Cue 12 of 12");
  assert.equal(cueLabel(0, 0), "No script");
});
test("speed and text size are labelled with their value and clamp", () => {
  assert.equal(speedLabel(1.2), "Speed 1.2×");
  assert.equal(fontLabel(48), "Text 48 px");
  assert.equal(stepSpeed(1, 1), 1.1);
  assert.equal(stepSpeed(1.1, 1), 1.2);   // no 1.2000000000000002
  assert.equal(stepSpeed(0.5, -1), 0.5);
  assert.equal(stepSpeed(3, 1), 3);
  assert.equal(stepFont(24, -1), 24);
  assert.equal(stepFont(96, 1), 96);
  assert.equal(stepFont(44, 1), 48);
});
test("a faster speed shows each cue for less time", () => {
  assert.equal(cueMs(1), 4000);
  assert.equal(cueMs(2), 2000);
  assert.ok(cueMs(0.5) > cueMs(1));
});
test("hotkeys: Space play, [ ] speed, - + text, M mirror; chords and arrows are not ours", () => {
  assert.equal(transportKey(" "), "play");
  assert.equal(transportKey("["), "speedDown");
  assert.equal(transportKey("]"), "speedUp");
  assert.equal(transportKey("-"), "textDown");
  assert.equal(transportKey("+"), "textUp");
  assert.equal(transportKey("m"), "mirror");
  assert.equal(transportKey(" ", { ctrl: true }), null);
  for (const k of ["ArrowDown", "ArrowLeft", "r", "Enter"]) assert.equal(transportKey(k), null);
});
test("3-2-1 then go", () => {
  assert.equal(nextCount(3), 2); assert.equal(nextCount(2), 1); assert.equal(nextCount(1), 0);
});
test("playing advances a cue and holds on the last one", () => {
  assert.deepEqual(advance(0, 3), { cur: 1, playing: true });
  assert.deepEqual(advance(2, 3), { cur: 2, playing: false });
  assert.deepEqual(advance(0, 0), { cur: 0, playing: false });
});
