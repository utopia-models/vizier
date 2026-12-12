import { useEffect, useRef, useState } from "react";
import { Linking, Pressable, ScrollView, View } from "react-native";
import { Text } from "../components/ui/text";
import { call } from "../api";
import { cn } from "../lib/utils";
import { useArrowScroll } from "../arrowScroll";
import { clampRow } from "../arrowScrollKeys";
import Rundown from "./Rundown";

type Ev = { t: number; hm: string; day?: string; kind: string; text: string; full?: string; ref?: string; link?: string };
type Line = { text: string; ref?: string; link?: string };
type Status = { doing: Line | null; next: Line[]; blocked: Line[]; source: string; at: number };
type Data = { header: string; events: Ev[]; errors?: Record<string, string>; status?: Status };
const evKey = (e: Ev) => e.t + "|" + e.text;
const open = (url?: string) => { if (url) Linking.openURL(url); };
const TAG: Record<string, string> = { send: "SENT", take: "TAKE", pr: "PR", card: "CARD" };
type Item = { id: string; title: string; detail: string; done: boolean };
const clock = (t: number) => { const d = new Date(t * 1000); return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); };
type View_ = { plan: boolean; title?: string; goal?: string; since?: number | null; with?: string; now?: string; items?: Item[]; current?: number | null; end?: { calls_booked: number; paid_started: number; videos_recorded: number } };
const ago = (t: number) => { const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60)); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };

// The session card on top (UTO-13900, Tyler 12-11: "the session in itself is not clear at all"): who the session is between, what you are
// working on (the plan's goal, else its title), when it started, how far along, and the step you are on now. Below it, each part says what it is.
function SessionCard({ v, done, total }: { v: View_; done: number; total: number }) {
  const what = v.plan ? (v.goal || v.title || "") : "";
  return (
    <View className="gap-1 rounded-xl bg-card px-4 py-3" style={{ boxShadow: "0 0 0 1px #81b6ff55" } as any}>
      <Text className="text-[11px] font-bold uppercase tracking-wider text-primary">Session · {v.with || "You and Agent Eagle"}</Text>
      {v.plan ? (
        <>
          <Text className="text-[17px] font-semibold">{what}</Text>
          {!!v.goal && !!v.title && v.title !== v.goal && <Text className="text-[12px] text-muted-foreground">{v.title}</Text>}
          <Text className="text-[12px] text-muted-foreground">{[v.since ? `Started ${clock(v.since)} (${ago(v.since)} ago)` : "", `${done} of ${total} steps done`].filter(Boolean).join(" · ")}</Text>
          <Text className="text-[14px]">{v.now ? <><Text className="font-bold text-primary">Now: </Text>{v.now}</> : "Every step is done."}</Text>
        </>
      ) : (
        <Text className="text-[14px] text-muted-foreground">No session running. When you and Eagle start working together, Eagle puts the goal and the steps here.</Text>
      )}
    </View>
  );
}


// The live status strip (Tyler 12-11 card): DOING NOW / NEXT / BLOCKED, each line with its UTO or PR number. Eagle sets it on every action
// (MCP set_session_status); with nothing set for 10 min it reads Eagle's session file, and says so. Prior art: the GitHub Actions run-status header.
function Ref({ l }: { l: Line }) {
  if (!l.ref) return null;
  return l.link
    ? <Pressable accessibilityRole="link" onPress={() => open(l.link)}><Text className="text-[12px] font-semibold text-primary">{l.ref}</Text></Pressable>
    : <Text className="text-[12px] font-semibold text-primary">{l.ref}</Text>;
}
function StatusCol({ label, tone, lines, empty }: { label: string; tone: string; lines: Line[]; empty: string }) {
  return (
    <View className="min-w-[200px] flex-1 gap-1 rounded-xl bg-card px-3 py-2.5">
      <Text className={cn("text-[11px] font-bold uppercase tracking-wider", tone)}>{label}</Text>
      {lines.length === 0 && <Text className="text-[13px] text-muted-foreground">{empty}</Text>}
      {lines.map((l, i) => (
        <View key={i} className="gap-0.5"><Text className="text-[13px]" numberOfLines={3}>{l.text}</Text><Ref l={l} /></View>
      ))}
    </View>
  );
}
function StatusStrip({ s }: { s: Status }) {
  return (
    <View className="gap-1.5">
      <View className="flex-row flex-wrap gap-2">
        <StatusCol label="Doing now" tone="text-primary" lines={s.doing ? [s.doing] : []} empty="Nothing running." />
        <StatusCol label="Next" tone="text-muted-foreground" lines={s.next} empty="Nothing queued." />
        <StatusCol label="Blocked" tone="text-destructive" lines={s.blocked} empty="Nothing blocked." />
      </View>
      <Text className="text-[11px] text-muted-foreground">{s.source}{s.source === "set by Eagle" ? ` · ${clock(s.at)}` : ""}</Text>
    </View>
  );
}

// The Session tab (Tyler 12-11): ONE line of data on top (block, window, counts, next), then the log of what happened, newest first. All of it comes
// from GET /api/vizier/session -> data, computed on Ra from the ledger, the take hub, merged PRs and answered cards. Up / Down move between rows, Enter (or a click) opens a row's detail, PageUp / PageDown scroll.
export default function Session() {
  const [d, setD] = useState<Data | null>(null);
  const [v, setV] = useState<View_ | null>(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(""), [shown, setShown] = useState("");   // the highlighted row, and the one whose detail is open (by key: a refresh never moves them)
  const evs = d?.events ?? [], kids = useRef<Record<string, any>>({});
  const idx = evs.findIndex(e => evKey(e) === sel);
  const sc = useArrowScroll({
    move: dir => { const e = evs[clampRow(idx, dir, evs.length)]; if (!e) return; setSel(evKey(e)); setTimeout(() => kids.current[evKey(e)]?.scrollIntoView?.({ block: "nearest", behavior: "smooth" }), 0); },
    open: () => { if (idx >= 0) setShown(h => (h === sel ? "" : sel)); },
    close: () => setShown(""),
  });
  useEffect(() => {
    let dead = false;
    const read = () => call("/api/vizier/session", undefined, 30000).then(r => { if (!dead) { setD(r.data); setV(r); setErr(""); } }).catch(e => { if (!dead) setErr(String(e?.message || e)); });
    read(); const iv = setInterval(read, 15000);
    return () => { dead = true; clearInterval(iv); };
  }, []);
  if (err && !d) return <View className="p-4"><Text className="text-destructive">Cannot read the session: {err}</Text></View>;
  if (!d) return <View className="p-4"><Text className="text-muted-foreground">Reading the session…</Text></View>;
  return (
    <ScrollView {...sc} {...({ dataSet: { hit: "1" } } as any)} style={{ minHeight: 0 }} className="flex-1"
      contentContainerStyle={{ padding: 16, paddingBottom: 28, gap: 8 }}>
      <Rundown />
      {d.status && <StatusStrip s={d.status} />}
      {v && <SessionCard v={v} done={(v.items ?? []).filter(i => i.done).length} total={(v.items ?? []).length} />}
      <Text className="text-[15px] font-semibold">{d.header}</Text>
      {Object.keys(d.errors ?? {}).length > 0 && <Text className="text-[12px] text-destructive">Not readable now: {Object.keys(d.errors!).join(", ")}</Text>}
      {d.events.length === 0 && <Text className="text-muted-foreground">Nothing has happened in this session yet.</Text>}
      {d.events.map(e => {
        const k = evKey(e), on = sel === k, det = shown === k;
        return (
          <Pressable key={k} ref={(n: any) => { kids.current[k] = n; }} accessibilityRole="button" accessibilityState={{ selected: on, expanded: det }}
            onPress={() => { setSel(k); setShown(h => (h === k ? "" : k)); }}
            className={cn("gap-2 rounded-xl bg-card px-3 py-2 active:opacity-70", on && "border border-primary")}>
            <View className="flex-row items-start gap-2">
              <Text className="w-[44px] pt-0.5 text-[10px] font-bold text-primary">{TAG[e.kind] ?? e.kind.toUpperCase()}</Text>
              <Text className="flex-1 text-[14px]">{e.text}</Text>
              <Text className="pt-0.5 text-[11px] text-muted-foreground">{e.hm}</Text>
            </View>
            {det && (
              <View className="gap-1 border-t border-border pt-2">
                <Text className="text-[14px]">{e.full || e.text}</Text>
                <Text className="text-[12px] text-muted-foreground">{[e.day, e.hm + " Cairo"].filter(Boolean).join(" · ")}</Text>
                {!!e.ref && <Ref l={{ text: "", ref: e.ref, link: e.link }} />}
              </View>
            )}
          </Pressable>
        );
      })}
    </ScrollView>
  );
}
