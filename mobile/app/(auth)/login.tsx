import { validateEmail } from "@gymnexus/api-client";
import { Link } from "expo-router";
import { useRef, useState } from "react";
import { StyleSheet, Text, type TextInputInstance, View } from "react-native";

import { useAuth } from "../../src/auth/AuthProvider";
import { Button } from "../../src/components/Button";
import { ErrorBanner } from "../../src/components/ErrorBanner";
import { Screen } from "../../src/components/Screen";
import { TextField } from "../../src/components/TextField";
import { type FieldErrors, feedbackFromError } from "../../src/forms";
import { colors, spacing, typography } from "../../src/theme";

export default function LoginScreen() {
  const { login } = useAuth();
  const passwordRef = useRef<TextInputInstance>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit() {
    if (submitting) return;
    const errors: FieldErrors = {};
    const emailError = validateEmail(email);
    if (emailError) errors.email = emailError;
    if (!password) errors.password = "Password is required.";
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;

    setSubmitting(true);
    try {
      // On success the protected-route guard in app/_layout.tsx shows the home screen.
      await login(email.trim(), password);
    } catch (error) {
      const feedback = feedbackFromError(error, ["email", "password"]);
      setFieldErrors(feedback.fieldErrors);
      setFormError(feedback.formError);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Screen>
      <View style={styles.header}>
        <Text style={styles.brand}>GymNexus AI</Text>
        <Text style={typography.title} accessibilityRole="header">
          Welcome back
        </Text>
        <Text style={typography.subtitle}>Sign in to manage your gym.</Text>
      </View>

      <ErrorBanner message={formError} />

      <TextField
        label="Email"
        value={email}
        onChangeText={setEmail}
        error={fieldErrors.email}
        placeholder="you@example.com"
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="email"
        keyboardType="email-address"
        textContentType="emailAddress"
        returnKeyType="next"
        submitBehavior="submit"
        onSubmitEditing={() => passwordRef.current?.focus()}
      />
      <TextField
        ref={passwordRef}
        label="Password"
        value={password}
        onChangeText={setPassword}
        error={fieldErrors.password}
        secureTextEntry
        autoComplete="current-password"
        textContentType="password"
        returnKeyType="go"
        onSubmitEditing={handleSubmit}
      />

      <Button title="Sign in" onPress={handleSubmit} loading={submitting} />

      <View style={styles.footer}>
        <Text style={typography.body}>New to GymNexus?</Text>
        <Link href="/register" replace style={styles.link} accessibilityRole="link">
          Create an account
        </Link>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { gap: spacing.sm, marginTop: spacing.xxl, marginBottom: spacing.sm },
  brand: { fontSize: 14, fontWeight: "700", color: colors.primary, letterSpacing: 0.5 },
  footer: { flexDirection: "row", gap: spacing.sm, justifyContent: "center", flexWrap: "wrap" },
  link: { fontSize: 15, fontWeight: "600", color: colors.primary },
});
