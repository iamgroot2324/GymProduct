import type { ReactElement, ReactNode } from "react";
import {
  KeyboardAvoidingView,
  Platform,
  type RefreshControlProps,
  ScrollView,
  StyleSheet,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, spacing } from "../theme";

interface ScreenProps {
  children: ReactNode;
  refreshControl?: ReactElement<RefreshControlProps>;
  /** Screens under a navigation header should pass ["bottom"]. */
  edges?: readonly ("top" | "bottom")[];
}

/** Safe-area aware, keyboard-avoiding, scrollable page container. */
export function Screen({ children, refreshControl, edges = ["top", "bottom"] }: ScreenProps) {
  return (
    <SafeAreaView style={styles.safeArea} edges={[...edges]}>
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <ScrollView
          contentContainerStyle={styles.content}
          keyboardShouldPersistTaps="handled"
          refreshControl={refreshControl}
        >
          {children}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: colors.background },
  flex: { flex: 1 },
  content: { flexGrow: 1, padding: spacing.xl, gap: spacing.lg },
});
