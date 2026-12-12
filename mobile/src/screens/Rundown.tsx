import { useCallback, useEffect, useState } from "react";
import { Linking, Pressable, TextInput, View } from "react-native";
import { Text } from "../components/ui/text";
import { call } from "../api";
import { cn } from "../lib/utils";

// The run-of-show (UTO-13842, Tyler 12-11: "much more we do in a session than calls ... so it's not just freeballed"). Today's blocks in order,
// each with what it is, why it makes money, est. minutes, the ready material and Done / Skip with the outcome recorded. NOW and NEXT are lit.
// Built on Ra from the fleet's queues (GET /api/vizier/session/rundown); prior art: broadcast rundown software (Rundown Studio, Cuez).
export type Block = { id: string; kind: string; title: string; why: string; usd: number; minutes: number; at: number | null; state: "open" | "done" | "skip";
  role: "now" | "next" | ""; outcome: string; position: number; ready: { script_id?: string; link?: string; desk?: string; note?: string } };
export type Summary = { total: number; done: number; skipped: number; open: number; minutes_left: number; usd_earned: number; usd_open: number; videos_recorded: number;
  by_kind: Record<string, number>; outputs: { id: string; kind: string; title: string; usd: number; outcome: string }[] };
export type RunDown = { blocks: Block[]; now: string | null; next: string | null; summary: Summary; errors?: Record<string, string> };

const KIND: Record<string, string> = { terac: "Terac", handshake: "Handshake", vsl: "VSL", lead_video: "Lead video", account_video: "Account video",
  network_video: "Network video", loan: "Loan", signing: "Signing", call: "Call", task: "Task" };
export const usd = (n: number) => (n ? "$" + (Number.isInteger(n) ? n : n.toFixed(2)) : "");
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Cairo" });   // Cairo, like the rest of the Session tab

function Ready({ b }: { b: Block }) {
  const r = b.ready, bits: string[] = [];
  if (r.script_id) bits.push("script on the prompter");
  if (r.desk && !r.script_id) bits.push("desk: " + r.desk);
  if (r.note) bits.push(r.note);
  if (!bits.length && !r.link) return <Text className="text-[12px] text-muted-foreground">Ready: nothing to load.</Text>;
  return (
    <View className="flex-row flex-wrap items-center gap-2">
      <Text className="text-[12px] text-muted-foreground">Ready: {bits.join(" · ")}</Text>
      {!!r.link && <Pressable accessibilityRole="link" onPress={() => Linking.openURL(r.link!)}><Text className="text-[12px] font-semibold text-primary">Open link</Text></Pressable>}
    </View>
  );
}

function Row({ b, onSet }: { b: Block; onSet: (id: string, state: string, outcome: string) => void }) {
  const [outcome, setOutcome] = useState("");
  const open = b.state === "open", lit = b.role === "now";
  return (
    <View className={cn("gap-1.5 rounded-xl bg-card px-3 py-2.5", lit && "border border-primary", !open && "opacity-60")} accessibilityLabel={`${KIND[b.kind] ?? b.kind}: ${b.title}`}>
      <View className="flex-row items-start gap-2">
        <Text className={cn("w-[52px] pt-0.5 text-[10px] font-bold uppercase", lit ? "text-primary" : "text-muted-foreground")}>{b.role === "now" ? "NOW" : b.role === "next" ? "NEXT" : b.state === "done" ? "DONE" : b.state === "skip" ? "SKIPPED" : `#${b.position}`}</Text>
        <View className="flex-1 gap-0.5">
          <Text className="text-[15px] font-semibold">{b.title}</Text>
          <Text className="text-[12px] text-muted-foreground">{[KIND[b.kind] ?? b.kind, usd(b.usd), `~${b.minutes} min`, b.at ? "at " + clock(b.at) : ""].filter(Boolean).join(" · ")}</Text>
        </View>
      </View>
      {open && <Text className="text-[13px]">{b.why}</Text>}
      {open && <Ready b={b} />}
      {!open && !!b.outcome && <Text className="text-[13px]">Outcome: {b.outcome}</Text>}
      {open && (lit || b.role === "next") && (
        <View className="flex-row flex-wrap items-center gap-2 pt-1">
          <TextInput value={outcome} onChangeText={setOutcome} placeholder="Outcome (what came of it)" accessibilityLabel="Outcome"
            className="min-w-[160px] flex-1 rounded-lg bg-background px-3 py-1.5 text-[13px] text-foreground" />
          <Pressable accessibilityRole="button" onPress={() => onSet(b.id, "done", outcome)} className="rounded-lg bg-primary px-3 py-1.5 active:opacity-70"><Text className="text-[13px] font-bold text-primary-foreground">Done</Text></Pressable>
          <Pressable accessibilityRole="button" onPress={() => onSet(b.id, "skip", outcome)} className="rounded-lg border border-border bg-background px-3 py-1.5 active:opacity-70"><Text className="text-[13px] font-semibold">Skip</Text></Pressable>
        </View>
      )}
      {!open && <Pressable accessibilityRole="button" onPress={() => onSet(b.id, "open", "")}><Text className="text-[12px] font-semibold text-primary">Reopen</Text></Pressable>}
    </View>
  );
}

function Summary_({ s }: { s: Summary }) {
  const kinds = Object.entries(s.by_kind).map(([k, n]) => `${n} ${KIND[k] ?? k}`).join(", ");
  return (
    <View className="gap-1 rounded-xl bg-card px-4 py-3">
      <Text className="text-[11px] font-bold uppercase tracking-wider text-primary">{s.open === 0 && s.total > 0 ? "Session summary" : "So far"}</Text>
      <Text className="text-[15px] font-semibold">{s.done} of {s.total} blocks done · {s.videos_recorded} videos recorded · {usd(s.usd_earned) || "$0"} earned</Text>
      <Text className="text-[12px] text-muted-foreground">{[kinds, s.skipped ? `${s.skipped} skipped` : "", s.open ? `${s.open} left, about ${s.minutes_left} min${s.usd_open ? ", " + usd(s.usd_open) + " open" : ""}` : ""].filter(Boolean).join(" · ")}</Text>
      {s.outputs.map(o => <Text key={o.id} className="text-[13px]">• {o.title}{o.outcome ? ` — ${o.outcome}` : ""}</Text>)}
    </View>
  );
}

export default function Rundown() {
  const [r, setR] = useState<RunDown | null>(null);
  const [err, setErr] = useState("");
  const read = useCallback(() => call("/api/vizier/session/rundown", undefined, 30000).then(x => { setR(x); setErr(""); }).catch(e => setErr(String(e?.message || e))), []);
  useEffect(() => { read(); const iv = setInterval(read, 15000); return () => clearInterval(iv); }, [read]);
  const set = (id: string, state: string, outcome: string) =>
    call("/session/block", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, state, outcome }) }, 15000)
      .then(x => { setR(x); setErr(""); }).catch(e => setErr(String(e?.message || e)));
  if (!r) return <Text className="text-muted-foreground">{err ? `Cannot read the run-of-show: ${err}` : "Reading the run-of-show…"}</Text>;
  return (
    <View className="gap-2">
      <Text className="text-[11px] font-bold uppercase tracking-wider text-primary">Run-of-show · today</Text>
      <Summary_ s={r.summary} />
      {r.blocks.length === 0 && <Text className="text-muted-foreground">No blocks yet. The fleet puts today's money work here: Terac, Handshake, VSLs, videos, loans, calls.</Text>}
      {r.blocks.map(b => <Row key={b.id} b={b} onSet={set} />)}
      {Object.keys(r.errors ?? {}).length > 0 && <Text className="text-[12px] text-destructive">Not readable now: {Object.keys(r.errors!).join(", ")}</Text>}
      {!!err && <Text className="text-[12px] text-destructive">{err}</Text>}
    </View>
  );
}
