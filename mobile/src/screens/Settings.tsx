import { useEffect, useState } from "react";
import { View } from "react-native";
import { Text } from "../components/ui/text";
import { BUILD } from "../build";
import { updateInfo } from "../updates";
import { TAILNET, call } from "../api";
import { pairedToken } from "../pair";

// "Listening device": read-only. GET /calls/listen/check with this device's token answers 200 (paired) or 403; it never opens a call.
function usePaired() {
  const [s, setS] = useState("Checking");
  useEffect(() => {
    let dead = false;
    (async () => {
      const t = await pairedToken();
      if (!t) return !dead && setS("Not paired");
      try { await call("/api/vizier/calls/listen/check", { headers: { "X-Vizier-Listen": t } }, 6000); !dead && setS("Paired"); }
      catch (e: any) { !dead && setS(e?.status === 403 ? "Not paired" : "Unknown (cannot reach Eagle Live)"); }
    })();
    return () => { dead = true; };
  }, []);
  return s;
}

export default function Settings() {
  const paired = usePaired();
  const rows: [string, string][] = [["Build", BUILD.sha], ["Version", BUILD.version], ["Platform", BUILD.platform], ["Built", BUILD.builtAt || "n/a"], ...((u => u ? [["Update", u.embedded ? "embedded (APK)" : String(u.updateId).slice(0, 8)] as [string, string]] : [])(updateInfo())), ["Eagle Live", TAILNET], ["Listening device", paired]];
  return (
    <View className="gap-3 p-4">
      {rows.map(([k, v]) => (
        <View key={k} className="flex-row items-center justify-between rounded-xl bg-card px-4 py-3">
          <Text className="text-muted-foreground">{k}</Text>
          <Text className={k === "Listening device" ? (v === "Paired" ? "font-semibold text-success" : "font-semibold text-destructive") : "font-semibold"} selectable accessibilityLabel={k === "Build" ? "Build hash" : undefined}>{v}</Text>
        </View>
      ))}
    </View>
  );
}
