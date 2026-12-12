// The Calendar tab's past calls (UTO-13841, copied from Granola "Your notes" and Fireflies Home): newest first, each with title, date, length and a
// follow-up chip, searchable by title or summary; opening one shows the SUMMARY first, the transcript behind a tab (Cluely "Show Summary" / "Copy Transcript").
export type Rec = { id: string; title?: string; started_at?: number | null; ended_at?: number | null; lines?: number; summary?: string; followup?: string };
export type Tline = { speaker?: string; text?: string; t?: number };

/** Newest first; a recording with no start time sorts last. */
export const newestFirst = (rs: Rec[]): Rec[] => [...rs].sort((a, b) => (b.started_at ?? 0) - (a.started_at ?? 0));

/** Every word typed must appear in the title, the summary or the follow-up status (case-insensitive); an empty query keeps all. */
export function search(rs: Rec[], q: string): Rec[] {
  const w = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!w.length) return rs;
  return rs.filter(r => { const hay = `${r.title ?? ""} ${r.summary ?? ""} ${r.followup ?? ""}`.toLowerCase(); return w.every(x => hay.includes(x)); });
}

/** "12m", "1h 05m"; blank when the call has no end. */
export function lengthOf(r: Rec): string {
  if (!r.started_at || !r.ended_at || r.ended_at < r.started_at) return "";
  const m = Math.round((r.ended_at - r.started_at) / 60);
  return m < 60 ? `${Math.max(1, m)}m` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

/** The text the Copy transcript button puts on the clipboard. */
export const transcriptText = (ls: Tline[]): string => ls.map(l => `${l.speaker === "ME" ? "ME" : "THEM"}: ${l.text ?? ""}`).join("\n");

/** What a call opens on: its summary, or a plain line when none was written yet (never the transcript first). */
export const openingText = (summary?: string): string => (summary && summary.trim()) || "No summary yet. The transcript is under Transcript.";
