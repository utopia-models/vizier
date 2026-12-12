// The laptop's Prompter: the same take path as the desktop page (app/ui/app2core.js), on the one app. The script is the SERVER's speaker script (GET /speaker-script),
// the line is moved only by his keys (Up / Down), every move is POSTed to /prompter/position (the cursor Eagle and the take's row_times follow; an unchanged one is
// re-sent every 5 s), Right / Left step the queue (POST /queue/go). No take buttons: he starts and stops OBS himself; the position posts are what the take's row_times follow.
// Arrow keys: the desktop app registers Up/Down/Left/Right/Tab as GLOBAL hotkeys (app/src/main.rs), so the page never sees them as key events; the app calls
// window.vizierStep(+-1) / window.vizierPart(+-1) instead (the same hooks the classic page defines). Both paths are bound here.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Image, Pressable, ScrollView, View } from "react-native";
import { Text } from "../components/ui/text";
import { cn } from "../lib/utils";
import { call, TAILNET } from "../api";
import { clampLine, keyAction, positionBody, shouldSend } from "../prompterKeys";
import { HOTKEY, advance, cueLabel, cueMs, fontLabel, nextCount, speedLabel, stepFont, stepSpeed, transportKey, type Act } from "../transport";
import { follow } from "../follow";
import { useListen } from "../voice";

type View_ = { id: string; title: string; sha: string; label: string; lines: string[]; pos: number; count: number };
const post = (path: string, body: unknown = {}, ms = 10000) => call(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }, ms);
const flat = (d: any): View_ => ({
  id: d?.queue?.id || "", title: d?.title || d?.source || "speaker script", sha: d?.sha || "", label: d?.label?.label || d?.job || "",
  lines: (d?.sections ?? []).flatMap((s: any) => (s.lines ?? []).map((l: any) => String(l.text ?? l))), pos: d?.queue?.pos ?? 0, count: d?.queue?.count ?? 0,
});

type Ctx = { error?: string; domain?: { title: string } | null; system?: { title: string; description?: string } | null; components: { name: string; tool: string; kit: string[]; prior_art: string }[];
  script_version?: number | null; words: number; seconds: number; spec?: string | null; script_file?: string | null };
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

// One collapsed line under the title (Domain > System > components); a click opens the full panel OVER the script (absolute, so the cue never moves). The data is
// GET /queue/item-context (catalog + queue item), never typed by hand.
function ContextStrip({ id, open, setOpen }: { id: string; open: boolean; setOpen: (f: (o: boolean) => boolean) => void }) {
  const [c, setC] = useState<Ctx | null>(null);
  useEffect(() => { setC(null); if (!id) return; let off = false; call("/queue/item-context?id=" + encodeURIComponent(id), undefined, 8000).then(d => { if (!off) setC(d); }).catch(() => {}); return () => { off = true; }; }, [id]);
  if (!c) return null;
  const chain = c.system ? [c.domain?.title, c.system.title, ...c.components.map(x => x.name)].filter(Boolean).join(" > ") : (c.error || "no catalog System");
  const facts = `${c.script_version ? "v" + c.script_version + " · " : ""}${c.words} words · ~${mmss(c.seconds)}`;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel="Script context" accessibilityState={{ expanded: open }} onPress={() => setOpen(o => !o)} {...({ dataSet: { hit: "1" }, title: open ? "Close" : "Open the script context" } as any)}
      className="flex-row items-center gap-2 border-b border-border bg-card/40 px-4 py-1">
      <Text className="text-[12px] text-muted-foreground">{open ? "▾" : "▸"}</Text>
      <Text className="min-w-0 flex-1 text-[12px] text-muted-foreground" numberOfLines={1}>{chain}</Text>
      <Text className="text-[12px] text-muted-foreground">{facts}</Text>
    </Pressable>
  );
}
// A teardown script carries its diagram: the rundown (fleet eagle/video/rundown.py) names it in meta.diagram and the server serves it flat from app/ui as /ui/dia-<slug>.png.
// The queue id `universe:teardown-NN-<slug>` is the convention, so the strip needs no server change; no such file = no strip.
const diagramOf = (id: string) => { const m = /^universe:teardown-\d+-(.+)$/.exec(id || ""); return m ? `${TAILNET}/ui/dia-${m[1]}.png` : ""; };
function DiagramStrip({ src }: { src: string }) {
  const [ok, setOk] = useState(true);
  useEffect(() => setOk(true), [src]);
  if (!ok) return null;
  return <View className="border-b border-border bg-white px-4 py-1" style={{ height: 150 }}><Image accessibilityLabel="The system diagram" source={{ uri: src }} resizeMode="contain" style={{ width: "100%", height: "100%" } as any} onError={() => setOk(false)} /></View>;
}
function ContextPanel({ id, onClose }: { id: string; onClose: () => void }) {
  const [c, setC] = useState<Ctx | null>(null);
  useEffect(() => { call("/queue/item-context?id=" + encodeURIComponent(id), undefined, 8000).then(setC).catch(() => {}); }, [id]);
  if (!c) return null;
  const row = (k: string, v: string) => <View className="flex-row gap-2"><Text className="w-28 text-[13px] text-muted-foreground">{k}</Text><Text className="min-w-0 flex-1 text-[13px]">{v}</Text></View>;
  return (
    <View {...({ dataSet: { hit: "1" } } as any)} className="absolute left-0 right-0 top-0 z-10 max-h-[70%] border-b border-border bg-background px-4 py-3" style={{ overflow: "scroll" } as any}>
      <Pressable accessibilityRole="button" accessibilityLabel="Close script context" onPress={onClose} className="self-end pb-1"><Text className="text-[13px] text-muted-foreground">Close</Text></Pressable>
      {row("Domain", c.domain?.title || "none")}
      {row("System", c.system ? c.system.title + (c.system.description ? " · " + c.system.description : "") : c.error || "none")}
      {row("Script", `${c.script_version ? "version " + c.script_version : "version none listed"} · ${c.words} words · ~${mmss(c.seconds)} at 2.5 words/s${c.spec ? " · spec " + c.spec : ""}${c.script_file ? " · " + c.script_file : ""}`)}
      {c.components.map(x => <View key={x.name} className="mt-2"><Text className="text-[13px] font-semibold">{x.name}</Text>{row("Main tool", x.tool || "none listed")}{row("Kit", x.kit.length ? x.kit.join(", ") : "kit: none listed")}{!!x.prior_art && row("Prior art", x.prior_art)}</View>)}
    </View>
  );
}

export default function LaptopPrompter() {
  const [v, setV] = useState<View_ | null>(null), [cur, setCur] = useState(0), [err, setErr] = useState(""), [font, setFont] = useState(44);
  const [ctxOpen, setCtxOpen] = useState(false), [flash, setFlash] = useState(""), [vh, setVh] = useState(600);   // vh: the scroll viewport height (above the control bar); as bottom padding it lets the last cue reach the top
  // transport (UTO-13841): play steps the cue on a timer after a 3-2-1; speed, mirror and voice-follow are his; nothing starts a take
  const [playing, setPlaying] = useState(false), [count, setCount] = useState(0), [speed, setSpeed] = useState(1), [mirror, setMirror] = useState(false);
  const [voice, setVoice] = useState(false), [voiceNote, setVoiceNote] = useState("");
  const sha = useRef(""), curRef = useRef(0), vRef = useRef<View_ | null>(null), scroller = useRef<any>(null), h = useRef(600);
  curRef.current = cur; vRef.current = v;
  const say = (m: string) => { setFlash(m); setTimeout(() => setFlash(""), 2500); };

  const load = useCallback(async () => {
    try {
      const d = await call("/speaker-script", undefined, 8000), n = flat(d);
      if (n.sha !== sha.current) { sha.current = n.sha; setCur(0); }   // a new script starts on its first line; otherwise only his keys move the line
      setV(n); setErr("");
    } catch (e: any) { setErr(String(e?.message ?? e)); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);

  // where he is: POST /prompter/position on every move, and an unchanged one every 5 s so a restarted server learns it
  const lastBody = useRef(""), lastAt = useRef(0);
  const report = useCallback((force = false) => {
    const s = vRef.current; if (!s) return;
    const body = positionBody(s.title, s.lines, curRef.current), j = JSON.stringify(body);
    if (!shouldSend(lastBody.current, j, lastAt.current, Date.now(), s.lines.length, force)) return;
    lastBody.current = j; lastAt.current = Date.now();
    post("/prompter/position", body, 6000).catch(() => {});
  }, []);
  useEffect(() => { report(); }, [cur, v?.sha, v?.lines.length, report]);
  useEffect(() => { const t = setInterval(() => report(), 5000); return () => clearInterval(t); }, [report]);

  const move = useCallback((d: number) => { const n = vRef.current?.lines.length ?? 0; if (n) setCur(c => clampLine(c, d, n)); }, []);
  const step = useCallback(async (s: 1 | -1) => {
    try { await post("/queue/go", { step: s, lite: true }); await load(); } catch (e: any) { say(String(e?.message ?? e)); }
  }, [load]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT") return;
      const mods = { ctrl: e.ctrlKey, alt: e.altKey, meta: e.metaKey };
      const t = transportKey(e.key, mods);
      if (t) { if (!(e.target as HTMLElement)?.closest?.("button,[role=button]") || t !== "play") { actRef.current(t); e.preventDefault(); } return; }
      const a = keyAction(e.key, mods); if (!a) return;
      if (a.kind === "line") move(a.d); else step(a.d);
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey, true);   // one capture-phase listener (document + window would move twice)
    const w = window as any; w.vizierStep = (d: number) => move(d); w.vizierPart = (d: number) => step(d > 0 ? 1 : -1);
    return () => { window.removeEventListener("keydown", onKey, true); delete w.vizierStep; delete w.vizierPart; };
  }, [move, step]);
  const act = useCallback((a: Act) => {
    switch (a) {
      case "play": if (playing || count > 0) { setPlaying(false); setCount(0); } else if ((vRef.current?.lines.length ?? 0) > 0) setCount(3); break;
      case "prev": move(-1); break;
      case "next": move(1); break;
      case "speedUp": setSpeed(x => stepSpeed(x, 1)); break;
      case "speedDown": setSpeed(x => stepSpeed(x, -1)); break;
      case "textUp": setFont(f => stepFont(f, 1)); break;
      case "textDown": setFont(f => stepFont(f, -1)); break;
      case "mirror": setMirror(m => !m); break;
    }
  }, [playing, count, move]);
  const actRef = useRef(act); actRef.current = act;
  useEffect(() => { if (count <= 0) return; const t = setTimeout(() => { const n = nextCount(count); setCount(n); if (n === 0) setPlaying(true); }, 1000); return () => clearTimeout(t); }, [count]);
  useEffect(() => {
    if (!playing) return;
    const t = setTimeout(() => { const r = advance(curRef.current, vRef.current?.lines.length ?? 0); setCur(r.cur); if (!r.playing) setPlaying(false); }, cueMs(speed));
    return () => clearTimeout(t);
  }, [playing, cur, speed]);
  useEffect(() => { setPlaying(false); setCount(0); }, [v?.sha]);   // a new script never plays on by itself
  // voice-follow: the cue moves forward to the line he is saying (only forward, as on the phone)
  useListen(voice, (text) => { const n = follow(text, vRef.current?.lines ?? [], curRef.current); if (n !== curRef.current) setCur(n); }, setVoiceNote);
  // the current cue's top sits at the very top of the viewport on every cue change, script change, text-size change and text update. The offset is read from the DOM at
  // scroll time (cue rect minus the scroll node's rect plus its scrollTop), never from onLayout: react-native-web's onLayout is a ResizeObserver and does not fire when a
  // cue only MOVES (a script switch with same-size cues, a font step that changes the cues above), so cached y values went stale (the cause of the 12-12 regression).
  const lineEls = useRef<Record<number, any>>({});
  const align = useCallback((animated: boolean) => {
    const node = scroller.current?.getScrollableNode?.(), el = lineEls.current[curRef.current];
    if (!node || !el?.getBoundingClientRect) return;
    const y = el.getBoundingClientRect().top - node.getBoundingClientRect().top + node.scrollTop;
    scroller.current?.scrollTo({ y: Math.max(0, y), animated });
  }, []);
  const textKey = (v?.lines.length ?? 0) + ":" + (v?.lines.reduce((a, l) => a + l.length, 0) ?? 0);
  useLayoutEffect(() => { align(true); const r = requestAnimationFrame(() => align(false)); return () => cancelAnimationFrame(r); }, [cur, font, v?.sha, textKey, vh, align]);

  const lines = v?.lines ?? [];
  const script = v ? (v.count ? `Script ${v.pos + 1} of ${v.count}` : "Script") : "Loading";
  const hit = { dataSet: { hit: "1" } } as any;
  return (
    <View className="flex-1" style={{ minHeight: 0 }}>
      <View className="flex-row items-center gap-3 border-b border-border px-4 py-2">
        <View className="min-w-0 flex-1"><Text className="text-[17px] font-semibold" numberOfLines={1}>{v?.label || v?.title || "Prompter"}</Text><Text className="text-[13px] text-muted-foreground">{script} · {cueLabel(cur, lines.length)}{playing ? " · playing" : ""}</Text></View>
      </View>
      {!!v?.id && <ContextStrip id={v.id} open={ctxOpen} setOpen={setCtxOpen} />}
      {!!diagramOf(v?.id || "") && <DiagramStrip src={diagramOf(v?.id || "")} />}
      {!!err && <Text className="px-4 py-1 text-sm text-destructive">Cannot reach Eagle Live: {err}</Text>}
      <View className="flex-1" style={{ minHeight: 0 }} onLayout={e => { h.current = e.nativeEvent.layout.height; setVh(h.current); }}>
        <ScrollView ref={scroller} {...hit} style={[{ minHeight: 0 }, mirror ? ({ transform: [{ scaleX: -1 }] } as any) : null]} showsVerticalScrollIndicator onContentSizeChange={() => align(false)} contentContainerStyle={{ paddingTop: 8, paddingBottom: vh, paddingHorizontal: 48 }}>
          {lines.length === 0 && <Text className="text-[28px] font-semibold text-muted-foreground">{err ? "No script yet." : "Loading the script..."}</Text>}
          {lines.map((t, i) => (
            <Text key={i} ref={(r: any) => { lineEls.current[i] = r; }}
              className={cn("mb-4 font-semibold", i < cur ? "text-foreground/30" : i === cur ? "text-foreground" : "text-muted-foreground")} style={{ fontSize: font, lineHeight: font * 1.35 }}>{t}</Text>
          ))}
        </ScrollView>
        {ctxOpen && !!v?.id && <ContextPanel id={v.id} onClose={() => setCtxOpen(false)} />}
        {count > 0 && <View pointerEvents="none" className="absolute inset-0 items-center justify-center bg-background/70"><Text className="text-[96px] font-bold text-primary">{count}</Text></View>}
        {!!flash && <View className="absolute bottom-4 self-center rounded-full bg-card px-4 py-2"><Text className="text-base">{flash}</Text></View>}
      </View>
      <View {...hit} accessibilityRole="toolbar" accessibilityLabel="Prompter controls" className="flex-row flex-wrap items-center gap-x-4 gap-y-2 border-t border-border px-3 py-2">
        <Group>
          <Ctl label="Prev cue" icon="‹" hot={HOTKEY.prev} onPress={() => act("prev")} />
          <Ctl label={playing || count > 0 ? "Pause" : "Play"} icon={playing || count > 0 ? "❚❚" : "▶"} hot={HOTKEY.play} primary onPress={() => act("play")} />
          <Ctl label="Next cue" icon="›" hot={HOTKEY.next} onPress={() => act("next")} />
        </Group>
        <Group>
          <Ctl label="Prev script" icon="«" hot="Left" onPress={() => step(-1)} />
          <Ctl label="Next script" icon="»" hot="Right" onPress={() => step(1)} />
        </Group>
        <Stepper name="Speed" value={speedLabel(speed)} minus={() => act("speedDown")} plus={() => act("speedUp")} hotMinus={HOTKEY.speedDown} hotPlus={HOTKEY.speedUp} />
        <Stepper name="Text size" value={fontLabel(font)} minus={() => act("textDown")} plus={() => act("textUp")} hotMinus={HOTKEY.textDown} hotPlus={HOTKEY.textUp} />
        <Group>
          <Ctl label={mirror ? "Mirror on" : "Mirror"} icon="⇋" hot={HOTKEY.mirror} on={mirror} onPress={() => act("mirror")} />
          <Ctl label={voice ? "Voice follow on" : "Voice follow"} icon="🎙" hot="" on={voice} onPress={() => setVoice(x => !x)} />
        </Group>
        {voice && !!voiceNote && <Text className="text-xs text-muted-foreground">{voiceNote}</Text>}
      </View>
    </View>
  );
}

const Group = ({ children }: { children: any }) => <View className="flex-row items-center gap-1.5">{children}</View>;

/** One control: a word label (never a bare glyph), the hotkey under it, and the same text as its tooltip. */
const Ctl = ({ label, icon, hot, onPress, primary, on }: { label: string; icon: string; hot: string; onPress: () => void; primary?: boolean; on?: boolean }) => (
  <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityHint={hot ? "Hotkey " + hot : undefined} onPress={onPress} {...({ title: hot ? `${label} (${hot})` : label } as any)}
    className={cn("items-center rounded-lg border px-3 py-1.5", primary ? "border-primary bg-primary" : on ? "border-primary bg-primary/20" : "border-border bg-card")}>
    <Text className={cn("text-[13px] font-bold", primary && "text-primary-foreground")}>{icon ? icon + "  " : ""}{label}</Text>
    {!!hot && <Text className={cn("text-[10px]", primary ? "text-primary-foreground/80" : "text-muted-foreground")}>{hot}</Text>}
  </Pressable>
);

/** "Speed − 1.2× +" : two labelled buttons around the value as words ("Speed 1.2×"). */
const Stepper = ({ name, value, minus, plus, hotMinus, hotPlus }: { name: string; value: string; minus: () => void; plus: () => void; hotMinus: string; hotPlus: string }) => (
  <View className="flex-row items-center gap-1.5" accessibilityLabel={value}>
    <Ctl label={`${name} −`} icon="" hot={hotMinus} onPress={minus} />
    <Text className="min-w-[92px] text-center text-[14px] font-semibold" style={{ fontVariant: ["tabular-nums"] }}>{value}</Text>
    <Ctl label={`${name} +`} icon="" hot={hotPlus} onPress={plus} />
  </View>
);
