import { useCallback, useEffect, useMemo, useState } from "react";
import { Pressable, TextInput, View } from "react-native";
import { Text } from "../components/ui/text";
import { cn } from "../lib/utils";
import { call } from "../api";
import { lengthOf, newestFirst, openingText, search, transcriptText, type Rec, type Tline } from "../pastCalls";

type Detail = Rec & { lines: Tline[]; postcall?: { summary?: string; asks?: string[]; followup?: { status?: string; draft?: string } } };
const when = (t?: number | null) => (t ? new Date(t * 1000).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");

/** Past calls inside the Calendar tab: a search box, newest first; a tap opens the call on its Summary, with Transcript one tap away. */
export default function PastCalls() {
  const [rs, setRs] = useState<Rec[] | null>(null), [err, setErr] = useState(""), [q, setQ] = useState(""), [open, setOpen] = useState<string | null>(null);
  const read = useCallback(() => call("/api/vizier/calls/recordings", undefined, 15000).then(d => { setRs(newestFirst(d.recordings ?? [])); setErr(""); }).catch(e => setErr(String(e?.message || e))), []);
  useEffect(() => { read(); const iv = setInterval(read, 60000); return () => clearInterval(iv); }, [read]);
  const shown = useMemo(() => search(rs ?? [], q), [rs, q]);
  return (
    <View className="gap-1.5 pt-2">
      <Text className="text-[12px] font-bold uppercase tracking-wide text-muted-foreground">Past calls</Text>
      <TextInput value={q} onChangeText={setQ} placeholder="Search past calls" accessibilityLabel="Search past calls" placeholderTextColor="#888" autoCorrect={false}
        className="rounded-xl bg-card px-3 py-2 text-[14px] text-foreground" {...({ dataSet: { hit: "1" } } as any)} />
      {err && !rs ? <Text className="text-destructive">Cannot read past calls: {err}</Text> : null}
      {!rs && !err ? <Text className="text-muted-foreground">Reading past calls…</Text> : null}
      {rs && shown.length === 0 ? <Text className="text-[13px] text-muted-foreground">{q ? "No call matches." : "No calls yet."}</Text> : null}
      {shown.map(r => (
        <View key={r.id} className="rounded-xl bg-card">
          <Pressable accessibilityRole="button" accessibilityState={{ expanded: open === r.id }} onPress={() => setOpen(o => (o === r.id ? null : r.id))} className="flex-row items-start gap-3 px-3 py-2.5">
            <View className="flex-1">
              <Text className="text-[14px] font-medium" numberOfLines={1}>{r.title || "Call"}</Text>
              <Text className="text-[12px] text-muted-foreground" numberOfLines={1}>{[when(r.started_at), lengthOf(r), r.lines ? `${r.lines} lines` : ""].filter(Boolean).join(" · ")}</Text>
              {!!r.summary && open !== r.id && <Text className="mt-0.5 text-[12px] text-muted-foreground" numberOfLines={2}>{r.summary}</Text>}
            </View>
            {!!r.followup && r.followup !== "none" && <View className="rounded-full border border-primary px-2 py-0.5"><Text className="text-[11px] font-bold uppercase text-primary">{r.followup}</Text></View>}
          </Pressable>
          {open === r.id && <CallOpen id={r.id} />}
        </View>
      ))}
    </View>
  );
}

function CallOpen({ id }: { id: string }) {
  const [d, setD] = useState<Detail | null>(null), [err, setErr] = useState(""), [tab, setTab] = useState<"summary" | "transcript">("summary"), [note, setNote] = useState("");
  useEffect(() => { call("/api/vizier/calls/recordings/" + encodeURIComponent(id), undefined, 15000).then(setD).catch(e => setErr(String(e?.message || e))); }, [id]);
  if (err) return <Text className="px-3 pb-2 text-destructive">Cannot open this call: {err}</Text>;
  if (!d) return <Text className="px-3 pb-2 text-muted-foreground">Opening…</Text>;
  const pc = d.postcall ?? {}, copy = async () => { try { await (navigator as any).clipboard.writeText(transcriptText(d.lines)); setNote("Copied"); } catch { setNote("Cannot copy here"); } setTimeout(() => setNote(""), 2000); };
  return (
    <View className="gap-2 border-t border-border px-3 pb-3 pt-2">
      <View className="flex-row items-center gap-2">
        {(["summary", "transcript"] as const).map(t => (
          <Pressable key={t} accessibilityRole="tab" accessibilityState={{ selected: tab === t }} onPress={() => setTab(t)} className={cn("rounded-full px-3 py-1", tab === t ? "bg-primary" : "bg-white/10")}>
            <Text className={cn("text-[12px] font-semibold", tab === t ? "text-primary-foreground" : "text-muted-foreground")}>{t === "summary" ? "Summary" : "Transcript"}</Text>
          </Pressable>
        ))}
        <View className="flex-1" />
        {tab === "transcript" && <Pressable accessibilityRole="button" onPress={copy} className="rounded-full bg-white/10 px-3 py-1"><Text className="text-[12px] font-semibold">{note || "Copy transcript"}</Text></Pressable>}
      </View>
      {tab === "summary" ? (
        <View className="gap-2">
          <Text className="text-[15px] leading-6">{openingText(pc.summary)}</Text>
          {!!pc.asks?.length && <View><Text className="mb-0.5 text-[11px] font-bold uppercase tracking-widest text-muted-foreground">What they asked</Text>{pc.asks.map((a, i) => <Text key={i} className="text-[14px] leading-5">• {a}</Text>)}</View>}
          {!!pc.followup?.draft && <View><Text className="mb-0.5 text-[11px] font-bold uppercase tracking-widest text-muted-foreground">Follow-up · {pc.followup.status || "none"}</Text><Text className="text-[14px] leading-5">{pc.followup.draft}</Text></View>}
        </View>
      ) : (
        <View className="gap-1.5">
          {d.lines.length === 0 && <Text className="text-muted-foreground">No transcript was kept.</Text>}
          {d.lines.map((l, i) => <Text key={i} className="text-[14px] leading-5"><Text className="text-[11px] font-bold tracking-widest text-primary">{l.speaker === "ME" ? "ME  " : "THEM  "}</Text>{l.text}</Text>)}
        </View>
      )}
    </View>
  );
}
