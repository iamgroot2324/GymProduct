import { StyleSheet, Text, View } from "react-native";

import { colors, radius, spacing } from "../theme";

/** Form-level error (e.g. invalid credentials). Announced to screen readers. */
export function ErrorBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <View style={styles.banner} accessibilityRole="alert" accessibilityLiveRegion="assertive">
      <Text style={styles.text}>{message}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    backgroundColor: colors.dangerSurface,
    borderColor: colors.danger,
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.md,
  },
  text: { color: colors.danger, fontSize: 14 },
});
