import { Stack } from "expo-router";

export const unstable_settings = { initialRouteName: "login" };

/** Screens for signed-out users (guarded in app/_layout.tsx). */
export default function AuthLayout() {
  return (
    <Stack screenOptions={{ headerShown: false }}>
      <Stack.Screen name="login" />
      <Stack.Screen name="register" />
    </Stack>
  );
}
