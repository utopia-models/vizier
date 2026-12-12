import { useCallback, useEffect, useState } from "react";
import { Linking, Pressable, ScrollView, View } from "react-native";
import { Text } from "../components/ui/text";
import { call } from "../api";
import { cn } from "../lib/utils";
import { useArrowScroll } from "../arrowScroll";
import PastCalls from "./PastCalls";

type Ev = { summary: string; start: string; end: string; all_day: boolean; time: string; now: boolean; location?: string; url?: string };
type Day = { date: string; label: string; today: boolean; events: Ev[] };
type Cal = { calendar: "ok" | "none" | "unreadable"; source: string; tz: string; from: string; to: string; days: Day[]; error?: string };

const SPANS = [[1, "Today"], [7, "Week"], [14, "2 weeks"]] as const;
const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const shift = (s: string, n: number) => { const [y, m, d] = s.split("-").map(Number); return iso(new Date(y, m - 1, d + n)); };

// The Calendar tab (UTO-13896): his own calendar inside Eagle Live, read only (GET /api/vizier/calendar), so he never opens the calendar app.
// Today, a week or two weeks, day by day in this device's zone; ‹ › move by that span. Refreshes every minute.
export default function Calendar() {
  const [span, setSpan] = useState<number>(7);
  const [from, setFrom] = useState<string>(iso(new Date()));
  const [c, setC] = useState<Cal | null>(null);
  const [err, setErr] = useState("");
  const read = useCallback(() => {
    const tz = zone();
    return call(`/api/vizier/calendar?days=${span}&from=${from}${tz ? "&tz=" + encodeURIComponent(tz) : ""}`, undefined, 20000)
      .then((d: Cal) => { setC(d); setErr(""); }).catch(e => setErr(String(e?.message || e)));
  }, [span, from]);
  useEffect(() => { let dead = false; const go = () => { if (!dead) read(); }; go(); const iv = setInterval(go, 60000); return () => { dead = true; clearInterval(iv); }; }, [read]);
  const sc = useArrowScroll();
  const today = iso(new Date());
  const count = c ? c.days.reduce((n, d) => n + d.events.length, 0) : 0;
  return (
    <ScrollView {...sc} {...({ dataSet: { hit: "1" } } as any)} style={{ minHeight: 0 }} className="flex-1" contentContainerStyle={{ padding: 16, paddingBottom: 28, gap: 12 }}>
      <View className="flex-row items-center gap-1.5">
        {SPANS.map(([n, l]) => (
          <Pressable key={n} accessibilityRole="button" onPress={() => setSpan(n)} className={cn("rounded-full px-3 py-1", span === n ? "bg-primary" : "bg-card")}>
            <Text className={cn("text-[12px] font-semibold", span === n ? "text-primary-foreground" : "text-muted-foreground")}>{l}</Text>
          </Pressable>
        ))}
        <View className="flex-1" />
        <Pressable accessibilityRole="button" accessibilityLabel="Earlier" onPress={() => setFrom(f => shift(f, -span))} className="rounded-full bg-card px-3 py-1"><Text className="text-[13px] font-bold">‹</Text></Pressable>
        {from !== today && <Pressable accessibilityRole="button" onPress={() => setFrom(today)} className="rounded-full bg-card px-3 py-1"><Text className="text-[12px] font-semibold">Today</Text></Pressable>}
        <Pressable accessibilityRole="button" accessibilityLabel="Later" onPress={() => setFrom(f => shift(f, span))} className="rounded-full bg-card px-3 py-1"><Text className="text-[13px] font-bold">›</Text></Pressable>
      </View>
      {err && !c ? <Text className="text-destructive">Cannot read the calendar: {err}</Text> : null}
      {!c && !err ? <Text className="text-muted-foreground">Reading the calendar…</Text> : null}
      {c && c.calendar !== "ok" ? (
        <View className="rounded-xl bg-card px-3 py-2.5">
          <Text className="text-[13px] font-semibold">{c.calendar === "none" ? "No calendar connected" : "The calendar could not be read"}</Text>
          {!!c.error && <Text className="text-[12px] text-muted-foreground">{c.error}</Text>}
        </View>
      ) : null}
      {c && c.calendar === "ok" && count === 0 ? <Text className="text-muted-foreground">Nothing on the calendar {span === 1 ? "this day" : "in these days"}.</Text> : null}
      {c && c.days.filter(d => d.events.length || d.today || span === 1).map(d => (
        <View key={d.date} className="gap-1.5">
          <Text className={cn("text-[12px] font-bold uppercase tracking-wide", d.today ? "text-primary" : "text-muted-foreground")}>{d.today ? "Today · " : ""}{d.label}</Text>
          {d.events.length === 0 && <Text className="text-[13px] text-muted-foreground">Free</Text>}
          {d.events.map((e, i) => (
            <Pressable key={d.date + i} disabled={!e.url} onPress={() => e.url && Linking.openURL(e.url)}
              className={cn("flex-row items-start gap-3 rounded-xl px-3 py-2.5", e.now ? "bg-primary/20" : "bg-card")}>
              <Text className="w-[92px] pt-0.5 text-[12px] font-semibold text-muted-foreground">{e.time}</Text>
              <View className="flex-1">
                <Text className="text-[14px] font-medium">{e.summary}</Text>
                {!!e.location && <Text numberOfLines={1} className="text-[12px] text-muted-foreground">{e.location}</Text>}
              </View>
              {e.now && <Text className="pt-0.5 text-[11px] font-bold text-primary">NOW</Text>}
            </Pressable>
          ))}
        </View>
      ))}
      {c && <Text className="text-[11px] text-muted-foreground">Times in {c.tz} · read only</Text>}
      <PastCalls />
    </ScrollView>
  );
}
