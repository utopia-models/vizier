// The build this app is: the same hash on the laptop window and on com.utopia.eaglelive (UTO-11765 live check). Set at build time by VIZIER_BUILD_SHA.
import Constants from "expo-constants";
import { Platform } from "react-native";

const X = (Constants.expoConfig?.extra ?? {}) as { buildSha?: string; builtAt?: string };
export const BUILD = { sha: (X.buildSha || "dev").slice(0, 12), version: Constants.expoConfig?.version ?? "0", builtAt: X.builtAt || "", platform: Platform.OS };
