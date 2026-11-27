import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useState } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { AuthProvider, useAuth } from "../src/auth/AuthProvider";
import { Button } from "../src/components/Button";
import { colors, spacing, typography } from "../src/theme";

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <AuthProvider>
        <StatusBar style="dark" />
        <RootNavigator />
      </AuthProvider>
    </SafeAreaProvider>
  );
}

/**
 * Route protection: each group is only reachable while its guard is true. When the auth
 * status changes (sign in, sign out, session expired) expo-router redirects automatically.
 * These guards are a UX layer - the API authorizes every request on the server.
 */
function RootNavigator() {
  const { status } = useAuth();
  const signedIn = status === "authenticated";

  return (
    <View style={styles.root}>
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Protected guard={signedIn} redirectTo="/login">
          <Stack.Screen name="(app)" />
        </Stack.Protected>
        <Stack.Protected guard={!signedIn} redirectTo="/">
          <Stack.Screen name="(auth)" />
        </Stack.Protected>
      </Stack>
      {status === "loading" ? <LoadingOverlay /> : null}
      {status === "unreachable" ? <UnreachableOverlay /> : null}
    </View>
  );
}

function LoadingOverlay() {
  return (
    <View style={styles.overlay} accessibilityLabel="Restoring your session" accessible>
      <ActivityIndicator size="large" color={colors.primary} />
      <Text style={typography.subtitle}>Restoring your session…</Text>
    </View>
  );
}

function UnreachableOverlay() {
  const { restoreSession, signOutLocally } = useAuth();
  const [retrying, setRetrying] = useState(false);

  async function retry() {
    setRetrying(true);
    try {
      await restoreSession();
    } finally {
      setRetrying(false);
    }
  }

  return (
    <View style={styles.overlay}>
      <Text style={typography.title} accessibilityRole="header">
        Can&apos;t reach GymNexus
      </Text>
      <Text style={[typography.subtitle, styles.centered]}>
        Check your internet connection. If you are running the API locally, make sure
        EXPO_PUBLIC_API_URL points to an address this device can reach.
      </Text>
      <View style={styles.actions}>
        <Button title="Try again" onPress={retry} loading={retrying} />
        <Button title="Sign in with another account" variant="secondary" onPress={signOutLocally} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  overlay: {
    ...StyleSheet.absoluteFill,
    backgroundColor: colors.background,
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.lg,
    padding: spacing.xl,
  },
  centered: { textAlign: "center" },
  actions: { alignSelf: "stretch", gap: spacing.md },
});
