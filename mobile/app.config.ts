import type { ExpoConfig } from "expo/config";

// Eagle Live: the script reader for Tyler's phone (UTO-10212; renamed off com.utopia.vizier, UTO-13905). A SEPARATE Android app (not inside Eagle Eye). Colours from src/theme.json (dark glass + one blue accent; no flat gold).
// It reads the Vizier queue from Ra through the Eagle host (/api/vizier/*), the same two routes Eagle Eye uses:
// the tailnet IP over http first (WireGuard encrypts it, no DNS to break), the public origin + Cloudflare Access service token as the fallback.
import theme from "./src/theme.json";
const INK = theme.background;
// Self-updating (UTO-13905): the SAME self-hosted expo-updates server Eagle Eye 4.1.2 uses (eagle/mobile/update-server, protocol v1, never EAS).
// That server picks a release by runtimeVersion, so ours is namespaced ("eagle-live-N") and can never be served Eagle Eye's bundle (runtime "7").
// scripts/publish-update.sh exports a release into its releases dir. Bump RUNTIME only with a new APK (a native change).
const UPDATES = process.env.EAGLE_LIVE_UPDATES_URL || "http://100.127.249.81:8473/manifest";
const RUNTIME = "eagle-live-1";

const config: ExpoConfig = {
  name: "Eagle Live",
  slug: "eagle-live",
  scheme: ["eaglelive", "vizier"],   // vizier://pair?t= links already sent keep working
  version: "1.0.0",
  orientation: "portrait",
  icon: "./assets/icon.png",
  userInterfaceStyle: "dark",
  backgroundColor: INK,
  runtimeVersion: RUNTIME,
  updates: { url: UPDATES, enabled: true, checkAutomatically: "ON_LOAD", fallbackToCacheTimeout: 0 },
  android: {
    package: "com.utopia.eaglelive",   // was com.utopia.vizier (Vizier is legacy): a new app id, so the old 1.0.0 is uninstalled once by hand
    versionCode: Number(process.env.VIZIER_VERSION_CODE || 1),   // build-apk.sh sets it (one higher every build)
    adaptiveIcon: { backgroundColor: INK, foregroundImage: "./assets/icon-foreground.png", monochromeImage: "./assets/icon-mono.png" },
    predictiveBackGestureEnabled: false,
    permissions: ["INTERNET", "RECORD_AUDIO"],
  },
  web: { bundler: "metro", output: "single", favicon: "./assets/icon.png" },
  experiments: { baseUrl: "/app" },   // the web export is served by the Vizier server at /app/
  plugins: [
    "expo-sqlite",
    "expo-updates",
    "./plugins/withTailnetCleartext.js",   // cleartext http ONLY to Ra's tailnet IP; everything else https
    ["expo-speech-recognition", { microphonePermission: "Eagle Live listens on the phone to follow your voice and to hear \"start\" and \"stop\".", speechRecognitionPermission: "Eagle Live uses on-device speech recognition (works offline).", androidSpeechServicePackages: ["com.google.android.as", "com.google.android.googlequicksearchbox"] }],
    ["expo-splash-screen", { backgroundColor: INK, image: "./assets/icon-foreground.png", imageWidth: 180 }],
  ],
  // The Access service token (fleet-infra EAGLE_ACCESS_CLIENT_ID/SECRET) is injected at APK build, never committed.
  extra: {
    buildSha: process.env.VIZIER_BUILD_SHA || "dev",   // build-apk.sh and the web build set it to the git sha: Settings shows it on every surface
    builtAt: process.env.VIZIER_BUILT_AT || "",
    api: process.env.VIZIER_API_URL || "http://100.127.249.81:8794",
    fallback: process.env.VIZIER_FALLBACK_URL || "https://console.utopiamodels.ai",
    access: { id: process.env.EAGLE_ACCESS_ID || "", secret: process.env.EAGLE_ACCESS_SECRET || "" },
  },
};
export default config;
