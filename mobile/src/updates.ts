// Self-updating (UTO-13905, copied from Eagle Eye 4.1.2's eagle/mobile/src/lib/updates.ts): every time the app comes to the foreground it asks
// the self-hosted update server (app.config.ts `updates.url`) for a newer JS bundle, downloads it and reloads at once. No tap. Web: nothing to do.
import * as Updates from "expo-updates";
import { useEffect } from "react";
import { AppState, Platform } from "react-native";

export async function pullUpdate(): Promise<"none" | "applied" | "error"> {
  if (__DEV__ || Platform.OS === "web" || !Updates.isEnabled) return "none";
  try {
    const r = await Updates.checkForUpdateAsync();
    if (!r.isAvailable) return "none";
    await Updates.fetchUpdateAsync();
    await Updates.reloadAsync();
    return "applied";
  } catch { return "error"; }
}

export function useAutoUpdate() {
  useEffect(() => {
    if (Platform.OS === "web") return;
    // expo-updates already checked at launch (checkAutomatically ON_LOAD); this JS check waits so it does not share the first seconds with that fetch
    const first = setTimeout(pullUpdate, 4000);
    const sub = AppState.addEventListener("change", st => { if (st === "active") pullUpdate(); });
    return () => { clearTimeout(first); sub.remove(); };
  }, []);
}

/** What Settings shows: which update is running (null id = the bundle embedded in the APK). */
export const updateInfo = () => Platform.OS === "web" ? null : ({ updateId: Updates.updateId ?? null, embedded: Updates.isEmbeddedLaunch, runtime: Updates.runtimeVersion ?? null });
