import { Stack } from "expo-router";

/** Screens for signed-in users (guarded in app/_layout.tsx). */
export default function AppLayout() {
  return <Stack screenOptions={{ headerShown: false }} />;
}
