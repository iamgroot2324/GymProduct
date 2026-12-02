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
        <Stack.Screen name="payments/index" options={{ title: "Payments" }} />
        <Stack.Screen name="payments/[paymentId]" options={{ title: "Payment" }} />
        <Stack.Screen name="invoices/[invoiceId]/index" options={{ title: "Invoice" }} />
        <Stack.Screen name="invoices/[invoiceId]/pay" options={{ title: "Record cash payment" }} />
        <Stack.Screen name="attendance/my-code" options={{ title: "My check-in code" }} />
        <Stack.Screen name="attendance/my-visits" options={{ title: "My visits" }} />
        <Stack.Screen name="attendance/scan" options={{ title: "Scan check-in" }} />
        <Stack.Screen name="attendance/current" options={{ title: "In the gym now" }} />
        <Stack.Screen name="exercises/index" options={{ title: "Exercise library" }} />
        <Stack.Screen name="exercises/[exerciseId]" options={{ title: "Exercise" }} />
        <Stack.Screen name="my-workouts/index" options={{ title: "My workout plans" }} />
        <Stack.Screen name="my-workouts/[assignmentId]" options={{ title: "Workout plan" }} />
        <Stack.Screen name="workouts/[workoutId]" options={{ title: "Workout" }} />
        <Stack.Screen name="workouts/history" options={{ title: "Workout history" }} />
        <Stack.Screen name="sessions/index" options={{ title: "Personal training" }} />
        <Stack.Screen name="sessions/book" options={{ title: "Book a session" }} />
        <Stack.Screen name="schedule" options={{ title: "My schedule" }} />
        <Stack.Screen name="notifications" options={{ title: "Notifications" }} />
        <Stack.Screen name="session/[sessionId]" options={{ title: "Session" }} />
        <Stack.Screen name="trainer/index" options={{ title: "My training" }} />
        <Stack.Screen name="trainer/member/[memberId]" options={{ title: "Member progress" }} />
        <Stack.Screen name="workouts/progress" options={{ title: "My progress" }} />
        <Stack.Screen name="workout-plans/index" options={{ title: "Workout plans" }} />
        <Stack.Screen name="workout-plans/[planId]/index" options={{ title: "Workout plan" }} />
        <Stack.Screen name="workout-plans/[planId]/day/[dayNumber]" options={{ title: "Workout day" }} />
        <Stack.Screen name="ai/index" options={{ title: "AI features" }} />
        <Stack.Screen name="ai/chats" options={{ title: "AI chats" }} />
        <Stack.Screen name="ai/chat/[conversationId]" options={{ title: "AI chat" }} />
        <Stack.Screen name="ai/recommendations" options={{ title: "Workout recommendation" }} />
        <Stack.Screen name="ai/progress" options={{ title: "Progress predictions" }} />
      </Stack>
    </GymProvider>
  );
}
