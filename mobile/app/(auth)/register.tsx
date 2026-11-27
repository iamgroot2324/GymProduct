import {
  PASSWORD_MIN_LENGTH,
  validateEmail,
  validateName,
  validatePassword,
} from "@gymnexus/api-client";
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

export default function RegisterScreen() {
  const { register } = useAuth();
  const emailRef = useRef<TextInputInstance>(null);
  const passwordRef = useRef<TextInputInstance>(null);
  const confirmRef = useRef<TextInputInstance>(null);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function validate(): FieldErrors {
    const errors: FieldErrors = {};
    const nameError = validateName(fullName, "Full name");
    const emailError = validateEmail(email);
    const passwordError = validatePassword(password);
    if (nameError) errors.full_name = nameError;
    if (emailError) errors.email = emailError;
    if (passwordError) errors.password = passwordError;
    else if (confirmPassword !== password) errors.confirm_password = "Passwords do not match.";
    return errors;
  }

  async function handleSubmit() {
    if (submitting) return;
    const errors = validate();
    setFieldErrors(errors);
    setFormError(null);
    if (Object.keys(errors).length > 0) return;

    setSubmitting(true);
    try {
      // The new account is signed in immediately; the route guard shows the home screen.
      await register({ full_name: fullName.trim(), email: email.trim(), password });
    } catch (error) {
      const feedback = feedbackFromError(error, ["full_name", "email", "password"]);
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
          Create your account
        </Text>
        <Text style={typography.subtitle}>
          Gym owners and invited staff start here.
        </Text>
      </View>

      <ErrorBanner message={formError} />

      <TextField
        label="Full name"
        value={fullName}
        onChangeText={setFullName}
        error={fieldErrors.full_name}
        autoCapitalize="words"
        autoComplete="name"
        textContentType="name"
        returnKeyType="next"
        submitBehavior="submit"
        onSubmitEditing={() => emailRef.current?.focus()}
      />
      <TextField
        ref={emailRef}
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
        hint={`At least ${PASSWORD_MIN_LENGTH} characters, including a letter and a number.`}
        secureTextEntry
        autoComplete="new-password"
        textContentType="newPassword"
        returnKeyType="next"
        submitBehavior="submit"
        onSubmitEditing={() => confirmRef.current?.focus()}
      />
      <TextField
        ref={confirmRef}
        label="Confirm password"
        value={confirmPassword}
        onChangeText={setConfirmPassword}
        error={fieldErrors.confirm_password}
        secureTextEntry
        autoComplete="new-password"
        textContentType="newPassword"
        returnKeyType="go"
        onSubmitEditing={handleSubmit}
      />

      <Button title="Create account" onPress={handleSubmit} loading={submitting} />

      <View style={styles.footer}>
        <Text style={typography.body}>Already have an account?</Text>
        <Link href="/login" replace style={styles.link} accessibilityRole="link">
          Sign in
        </Link>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { gap: spacing.sm, marginTop: spacing.xl, marginBottom: spacing.sm },
  brand: { fontSize: 14, fontWeight: "700", color: colors.primary, letterSpacing: 0.5 },
  footer: { flexDirection: "row", gap: spacing.sm, justifyContent: "center", flexWrap: "wrap" },
  link: { fontSize: 15, fontWeight: "600", color: colors.primary },
});
