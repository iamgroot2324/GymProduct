import { Stack } from "expo-router";

import { GymProvider } from "../../src/gym/GymProvider";
import { colors } from "../../src/theme";

/** Screens for signed-in users (guarded in app/_layout.tsx). */
export default function AppLayout() {
  return (
    <GymProvider>
      <Stack
        screenOptions={{
          headerTintColor: colors.primary,
          headerStyle: { backgroundColor: colors.surface },
          contentStyle: { backgroundColor: colors.background },
        }}
      >
        <Stack.Screen name="index" options={{ headerShown: false }} />
        <Stack.Screen name="members/index" options={{ title: "Members" }} />
        <Stack.Screen name="members/new" options={{ title: "Register member" }} />
        <Stack.Screen name="members/[memberId]/index" options={{ title: "Member" }} />
        <Stack.Screen name="members/[memberId]/edit" options={{ title: "Edit member" }} />
        <Stack.Screen name="members/[memberId]/assign" options={{ title: "Assign plan" }} />
        <Stack.Screen name="plans" options={{ title: "Membership plans" }} />
      </Stack>
    </GymProvider>
  );
}
