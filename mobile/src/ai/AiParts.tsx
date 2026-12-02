import type { AiCitation, AiMessage } from "@gymnexus/api-client";
import { StyleSheet, Text, View } from "react-native";

import { Badge } from "../components/ui";
import { colors, radius, spacing, typography } from "../theme";

/** "AI-generated" label plus the disclaimer returned by the API. */
export function AiNotice({ disclaimer }: { disclaimer: string | null | undefined }) {
  if (!disclaimer) return null;
  return (
    <View style={styles.notice} accessibilityRole="text">
      <Badge label="AI-generated" tone="info" />
      <Text style={typography.small}>{disclaimer}</Text>
    </View>
  );
}

export function Citations({ citations }: { citations: AiCitation[] }) {
  if (!citations.length) return null;
  return (
    <View style={styles.citations}>
      <Text style={typography.label}>Sources (gym knowledge base)</Text>
      {citations.map((c) => (
        <Text key={c.citation} style={typography.small}>
          {c.source}
        </Text>
      ))}
    </View>
  );
}

const SAFETY: Record<string, string> = {
  medical: "Health topic",
  specialist: "See a professional",
  unsafe: "Safety refusal",
  emergency: "Emergency guidance",
  eating_disorder: "Support guidance",
};

export function MessageBubble({ message: m }: { message: AiMessage }) {
  const mine = m.role === "user";
  return (
    <View style={[styles.bubble, mine ? styles.mine : styles.theirs]}>
      {!mine ? (
        <View style={styles.badges}>
          <Badge label="AI-generated" tone="info" />
          {m.advice_type ? (
            <Badge label={m.advice_type === "personalized" ? "Personalised" : "General advice"} tone={m.advice_type === "personalized" ? "success" : "neutral"} />
          ) : null}
          {m.safety_level && SAFETY[m.safety_level] ? <Badge label={SAFETY[m.safety_level] ?? ""} tone="warning" /> : null}
        </View>
      ) : null}
      <Text style={typography.body}>{m.content}</Text>
      {mine && m.status === "reply_failed" ? (
        <Text style={[typography.small, { color: colors.danger }]}>The assistant could not reply. Try again later.</Text>
      ) : null}
      <Citations citations={m.citations} />
      {!mine && m.disclaimer ? <Text style={typography.small}>{m.disclaimer}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  notice: { gap: spacing.xs, padding: spacing.md, borderRadius: radius.md, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border },
  citations: { marginTop: spacing.sm, gap: 2 },
  bubble: { padding: spacing.md, borderRadius: radius.md, gap: spacing.xs, marginBottom: spacing.sm },
  mine: { backgroundColor: "#DBEAFE", marginLeft: spacing.xxl },
  theirs: { backgroundColor: colors.surface, marginRight: spacing.xxl, borderWidth: 1, borderColor: colors.border },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
});
