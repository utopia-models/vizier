// One Vizier: tabs (Calls, Calendar, Prep, Prompter, Session) and Settings, one codebase for the phone (com.utopia.eaglelive) and the web build the laptop's Tauri window loads.
import { useEffect, useState } from "react";
import { Image, Platform, Pressable, View } from "react-native";
import { SafeAreaProvider, useSafeAreaInsets } from "react-native-safe-area-context";
import { Text } from "./components/ui/text";
import { cn } from "./lib/utils";
import { call } from "./api";
import { BUILD } from "./build";
import Calls from "./screens/Calls";
import Calendar from "./screens/Calendar";
import Prep from "./screens/Prep";
import Prompter from "./screens/Prompter";
import Settings from "./screens/Settings";
import Session from "./screens/Session";
import { usePairing } from "./pair";
import { useAutoUpdate } from "./updates";
import theme from "./theme.json";
import { glass, clearGlass, greyFill } from "./lib/glass";
import { WIN_BUTTONS, hoverFill } from "./winbuttons";
import { isDesktop, useClearWindow, useHitRects, useInteract, winCtl, startDrag, startResize, type Edge } from "./desktop";

export const TABS = [["calls", "Calls", Calls], ["calendar", "Calendar", Calendar], ["prep", "Prep", Prep], ["prompter", "Prompter", Prompter], ["session", "Session", Session], ["settings", "Settings", Settings]] as const;
type Id = (typeof TABS)[number][0];

const ds = (o: Record<string, string>) => ({ dataSet: o }) as any;   // react-native-web data-* attributes

// Resize grips (Cluely-style invisible edges and corners; each is a hit rect, so the click-through window takes the mouse there): [direction, box, cursor].
const E = 8, C = 14;
const EDGES: [Edge, Record<string, number>, string][] = [
  ["n", { top: 0, left: C, right: C, height: E }, "ns-resize"], ["s", { bottom: 0, left: C, right: C, height: E }, "ns-resize"],
  ["w", { left: 0, top: C, bottom: C, width: E }, "ew-resize"], ["e", { right: 0, top: C, bottom: C, width: E }, "ew-resize"],
  ["nw", { top: 0, left: 0, width: C, height: C }, "nwse-resize"], ["ne", { top: 0, right: 0, width: C, height: C }, "nesw-resize"],
  ["sw", { bottom: 0, left: 0, width: C, height: C }, "nesw-resize"], ["se", { bottom: 0, right: 0, width: C, height: C }, "nwse-resize"],
];
/** A press on the pill that is not on a button or tab moves the window (the native move loop). */
const dragFromPill = (ev: any) => {
  if (ev.button !== 0) return;
  const t = ev.target as HTMLElement | null;
  if (t?.closest?.('[role="button"],[role="tab"],button,a,input')) return;
  startDrag();
};

export default function App() { return <SafeAreaProvider><Shell /></SafeAreaProvider>; }

function Shell() {
  const [tab, setTab] = useState<Id>("calls");
  const insets = useSafeAreaInsets();
  usePairing();
  useAutoUpdate();   // OTA from the self-hosted update server (UTO-13905)
  // the desktop app's global Tab hotkey calls window.vizierTab (next panel), as on the classic page
  useEffect(() => { if (Platform.OS !== "web") return; const w = window as any; w.vizierTab = () => setTab(t => TABS[(TABS.findIndex(x => x[0] === t) + 1) % TABS.length][0]); return () => { delete w.vizierTab; }; }, []);
  // Pushed updates: the server sends {type:"ui", web:<bundle>} on /feed when it connects and whenever main moves; a window running another bundle reloads itself.
  useEffect(() => {
    if (Platform.OS !== "web" || typeof window === "undefined" || !/^https?:$/.test(location.protocol)) return;
    const mine = [...document.scripts].map(x => x.src.match(/(index-[0-9a-f]+\.js)/)?.[1]).find(Boolean);
    let ws: WebSocket | null = null, dead = false, timer: any;
    const open = () => {
      try { ws = new WebSocket(location.origin.replace(/^http/, "ws") + "/feed?web=" + (mine ?? "")); } catch { return; }
      ws.onmessage = e => { try { const m = JSON.parse(e.data); if (m.type === "ui" && m.web && mine && m.web !== mine) location.reload(); } catch {} };
      ws.onclose = () => { if (!dead) timer = setTimeout(open, 3000); };
    };
    open();
    return () => { dead = true; clearTimeout(timer); ws?.close(); };
  }, []);
  // tell Vizier which tab is front and which build this is (GET /state shows app_build)
  useEffect(() => { call("/api/vizier/state/front", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ tab, build: { sha: BUILD.sha, version: BUILD.version, built_at: 0 } }) }).catch(() => {}); }, [tab]);
  const Screen = TABS.find(t => t[0] === tab)![2];
  useHitRects();
  useClearWindow();
  const interact = useInteract();
  const [menu, setMenu] = useState(false);
  const desk = isDesktop();
  // Cluely's shape: a pill (logo, tabs, menu) and ONE glass card under it, 6 px apart. It fills the window: no width cap, no bars (Tyler 12-10).
  return (
    <View className={desk ? "flex-1" : "flex-1 bg-background"} style={{ paddingTop: (Platform.OS === "web" ? 0 : insets.top) + 6, paddingBottom: insets.bottom + 6, paddingHorizontal: 6, gap: 6 }}>
      <View {...ds({ hit: "1", tauriDragRegion: "" })} onPointerDown={desk ? dragFromPill : undefined} className="h-[50px] flex-row items-center gap-1 rounded-full pl-3 pr-2" style={{ ...(desk ? clearGlass : glass), zIndex: 40 }}>
        <View {...ds({ tauriDragRegion: "" })} className="mr-1 h-[26px] w-[26px] overflow-hidden rounded-[7px]"><Image source={require("../assets/icon.png")} accessibilityLabel="Eagle Live" style={{ width: 26, height: 26 }} /></View>
        <View accessibilityRole="tablist" className="flex-1 flex-row items-center">
          {TABS.map(([id, label]) => (
            <Pressable key={id} accessibilityRole="tab" accessibilityState={{ selected: tab === id }} onPress={() => setTab(id)} className={cn("rounded-full py-1.5", desk ? "px-3" : "px-2", tab === id && "bg-white/15")}>
              <Text className={cn("text-[12px] font-medium", tab === id ? "text-white" : "text-white/75")}>{label}</Text>
            </Pressable>
          ))}
        </View>
        {desk && interact !== null && <Text className="mr-1 text-[11px] text-muted-foreground">{interact ? "Interact · Alt+C" : "Click-through · Alt+C"}</Text>}
        {desk && (
          <Pressable accessibilityRole="button" accessibilityLabel="Menu" onPress={() => setMenu(m => !m)} className="mr-1 h-8 w-8 items-center justify-center rounded-full" style={greyFill}><Text className="text-[16px] font-bold leading-4 text-white">⋯</Text></Pressable>
        )}
        {desk && <WindowButtons />}
      </View>
      {menu && desk && (
        <View {...ds({ hit: "1" })} className="absolute right-[10px] top-[62px] z-50 w-56 rounded-2xl p-1.5" style={glass}>
          {([["Hide Eagle Live", "Alt+V", () => winCtl("hide")], [interact === true ? "Back to click-through" : "Interact (click Eagle Live)", "Alt+C", () => winCtl("interact")], ["Quit Eagle Live", "", () => winCtl("quit")]] as const).map(([l, k, f]) => (
            <Pressable key={l} accessibilityRole="button" onPress={() => { setMenu(false); f(); }} className="flex-row items-center justify-between rounded-xl px-3 py-2.5 active:bg-white/10"><Text className="text-[13px] font-medium">{l}</Text><Text className="text-[11px] text-muted-foreground">{k}</Text></Pressable>
          ))}
        </View>
      )}
      <View className="flex-1 overflow-hidden rounded-[22px]" style={[{ minHeight: 0 }, desk ? clearGlass : { ...glass, backgroundColor: theme.panel }]}><Screen /></View>
      {desk && EDGES.map(e => <View key={e[0]} {...ds({ hit: "1" })} onPointerDown={(ev: any) => { if (ev.button === 0) { ev.preventDefault?.(); startResize(e[0]); } }} style={{ position: "absolute", ...e[1], cursor: e[2] } as any} />)}
    </View>
  );
}

/** Minimize, maximize, close: a browser's three window buttons on the right of the pill, clicked with the mouse alone (UTO-13626).
 *  Under the mouse each one lights up (close in red) and says what it does. */
function WindowButtons() {
  const [tip, setTip] = useState<string | null>(null);
  return (
    <View className="flex-row items-center" style={{ gap: 2 }}>
      {WIN_BUTTONS.map(b => (
        <Pressable key={b.action} accessibilityRole="button" accessibilityLabel={b.label} accessibilityHint={b.tip}
          onHoverIn={() => setTip(b.tip)} onHoverOut={() => setTip(t => (t === b.tip ? null : t))}
          onPress={() => { setTip(null); winCtl(b.action); }}
          style={(st: any) => ({ width: 40, height: 34, borderRadius: 10, alignItems: "center", justifyContent: "center", backgroundColor: hoverFill(b, !!(st.hovered || st.pressed)) })}>
          <Text className="text-[16px] font-semibold leading-5 text-white">{b.glyph}</Text>
        </Pressable>
      ))}
      {tip && (
        <View pointerEvents="none" className="absolute right-0 top-[42px] z-50 rounded-lg px-2.5 py-1.5" style={{ backgroundColor: "rgba(20,19,26,0.92)" }}>
          <Text numberOfLines={1} className="text-[12px] text-white">{tip}</Text>
        </View>
      )}
    </View>
  );
}
