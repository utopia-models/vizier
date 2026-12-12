import test from "node:test";
import assert from "node:assert/strict";
import { lengthOf, newestFirst, openingText, search, transcriptText, type Rec } from "./pastCalls.ts";

const R: Rec[] = [
  { id: "a", title: "Northwind interview", started_at: 100, ended_at: 100 + 45 * 60, summary: "Asked about system design", followup: "drafted" },
  { id: "b", title: "Client call: Acme", started_at: 300, ended_at: 300 + 7200, summary: "Rate discussion", followup: "none" },
  { id: "c", title: "Old", started_at: null },
];
test("newest first, undated last", () => assert.deepEqual(newestFirst(R).map(r => r.id), ["b", "a", "c"]));
test("search matches every word in title, summary or follow-up", () => {
  assert.deepEqual(search(R, "northwind design").map(r => r.id), ["a"]);
  assert.deepEqual(search(R, "RATE acme").map(r => r.id), ["b"]);
  assert.deepEqual(search(R, "drafted").map(r => r.id), ["a"]);
  assert.deepEqual(search(R, "zzz"), []);
  assert.equal(search(R, "  ").length, 3);
});
test("length reads in minutes then hours", () => { assert.equal(lengthOf(R[0]), "45m"); assert.equal(lengthOf(R[1]), "2h 00m"); assert.equal(lengthOf(R[2]), ""); });
test("a call opens on its summary, never the transcript", () => {
  assert.equal(openingText("Short summary"), "Short summary");
  assert.match(openingText("  "), /No summary yet/);
});
test("copy transcript labels each side", () => assert.equal(transcriptText([{ speaker: "THEM", text: "Hi" }, { speaker: "ME", text: "Hello" }]), "THEM: Hi\nME: Hello"));
