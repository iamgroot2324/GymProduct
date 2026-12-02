import { describeError, type Membership, ROLE_LABELS } from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { RefreshControl, StyleSheet, Text, View } from "react-native";

import { useAuth } from "../../src/auth/AuthProvider";
import { api } from "../../src/auth/session";
import { Button } from "../../src/components/Button";
import { ErrorBanner } from "../../src/components/ErrorBanner";
import { Screen } from "../../src/components/Screen";
import { ChipPicker } from "../../src/components/ui";
import { useGym } from "../../src/gym/GymProvider";
import { PERMISSION_LABELS } from "../../src/labels";
import { colors, radius, spacing, typography } from "../../src/theme";

export default function HomeScreen() {
  const { user, memberships, logout, reloadProfile } = useAuth();
  const { memberships: usable, activeMembership, selectGym, can } = useGym();
  const router = useRouter();
  const [refreshing, setRefreshing] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unread, setUnread] = useState(0);
  const gymId = activeMembership?.gym.id ?? null;

  // Unread notification count, refreshed whenever the home screen is shown.
  useFocusEffect(
    useCallback(() => {
      if (!gymId) return;
      let active = true;
      api.inbox.unreadCount(gymId).then(
        (result) => active && setUnread(result.unread),
        () => undefined,
      );
      return () => {
        active = false;
      };
    }, [gymId]),
  );

  const handleRefresh = useCallback(async () => {
    setRefreshing(true);
    setError(null);
    try {
      await reloadProfile();
    } catch (refreshError) {
      setError(describeError(refreshError));
    } finally {
      setRefreshing(false);
    }
  }, [reloadProfile]);

  async function handleSignOut() {
    setSigningOut(true);
    try {
      await logout();
    } catch (signOutError) {
      setError(describeError(signOutError));
      setSigningOut(false);
    }
  }

  if (!user) return null; // unreachable while signed in; the route guard handles sign-out

  return (
    <Screen refreshControl={<RefreshControl refreshing={refreshing} onRefresh={handleRefresh} />}>
      <View style={styles.header}>
        <Text style={typography.small}>Signed in as</Text>
        <Text style={typography.title} accessibilityRole="header">
          {user.full_name}
        </Text>
        <Text style={typography.subtitle}>{user.email}</Text>
      </View>

      <ErrorBanner message={error} />

      {activeMembership ? (
        <View style={styles.card}>
          <Text style={styles.sectionTitle} accessibilityRole="header">
            Working in {activeMembership.gym.name}
          </Text>
          {usable.length > 1 ? (
            <ChipPicker
              label="Switch gym"
              options={usable.map((m) => ({ value: m.gym.id, label: m.gym.name }))}
              value={activeMembership.gym.id}
              onChange={selectGym}
            />
          ) : null}
          <View style={styles.actions}>
            <Button
              title={unread > 0 ? `Notifications (${unread} unread)` : "Notifications"}
              variant={unread > 0 ? "primary" : "secondary"}
              onPress={() => router.push("/notifications")}
            />
            {can("self:attendance") && activeMembership.member_id ? (
              <>
                <Button title="My check-in code" onPress={() => router.push("/attendance/my-code")} />
                <Button title="My visits" variant="secondary" onPress={() => router.push("/attendance/my-visits")} />
                {can("self:workouts") ? (
                  <Button title="My workout plans" variant="secondary" onPress={() => router.push("/my-workouts")} />
                ) : null}
                {can("self:workouts") ? (
                  <Button title="Personal training" variant="secondary" onPress={() => router.push("/sessions")} />
                ) : null}
              </>
            ) : null}
            {can("ai:use") ? (
              <Button title="AI features" variant="secondary" onPress={() => router.push("/ai")} />
            ) : null}
            {can("attendance:check_in") ? (
              <Button title="Scan check-in" onPress={() => router.push("/attendance/scan")} />
            ) : null}
            {can("attendance:read") ? (
              <Button title="In the gym now" variant="secondary" onPress={() => router.push("/attendance/current")} />
            ) : null}
            {can("members:read") ? (
              <Button title="Members" onPress={() => router.push("/members")} />
            ) : null}
            {activeMembership.role === "trainer" ? (
              <Button title="My training" onPress={() => router.push("/trainer")} />
            ) : null}
            {can("sessions:read") ? (
              <Button title="Training schedule" variant="secondary" onPress={() => router.push("/schedule")} />
            ) : null}
            {can("workouts:read") ? (
              <Button title="Workout plans" variant="secondary" onPress={() => router.push("/workout-plans")} />
            ) : null}
            {can("exercises:read") ? (
              <Button title="Exercise library" variant="secondary" onPress={() => router.push("/exercises")} />
            ) : null}
            {can("plans:read") ? (
              <Button title="Membership plans" variant="secondary" onPress={() => router.push("/plans")} />
            ) : null}
            {can("payments:read") ? (
              <Button title="Payments" variant="secondary" onPress={() => router.push("/payments")} />
            ) : null}
            {can("payments:verify") ? (
              <Button
                title="Review bank transfers"
                variant="secondary"
                onPress={() => router.push("/payments?filter=pending_transfers")}
              />
            ) : null}
          </View>
        </View>
      ) : null}

      <Text style={styles.sectionTitle} accessibilityRole="header">
        Your gyms
      </Text>
      {memberships.length === 0 ? (
        <NoGymYet />
      ) : (
        memberships.map((membership) => (
          <MembershipCard key={membership.id} membership={membership} />
        ))
      )}

      <View style={styles.footer}>
        <Button
          title="Sign out"
          variant="secondary"
          onPress={handleSignOut}
          loading={signingOut}
          accessibilityHint="Signs out and removes your session from this device"
        />
      </View>
    </Screen>
  );
}

function MembershipCard({ membership }: { membership: Membership }) {
  const { gym, role, status, permissions } = membership;
  const suspended = status !== "active" || gym.status !== "active";
  return (
    <View
      style={styles.card}
      accessible
      accessibilityLabel={`${gym.name}, ${ROLE_LABELS[role]}${suspended ? ", access suspended" : ""}`}
    >
      <View style={styles.cardHeader}>
        <Text style={styles.gymName}>{gym.name}</Text>
        <View style={styles.badge}>
          <Text style={styles.badgeText}>{ROLE_LABELS[role]}</Text>
        </View>
      </View>
      <Text style={typography.small}>
        {gym.timezone} · {gym.currency}
      </Text>
      {suspended ? (
        <Text style={styles.suspended}>
          {gym.status !== "active"
            ? "This gym is currently suspended."
            : "Your access to this gym has been suspended."}
        </Text>
      ) : (
        <View style={styles.permissions}>
          {permissions.map((permission) => (
            <View key={permission} style={styles.permission}>
              <Text style={styles.permissionText}>{PERMISSION_LABELS[permission]}</Text>
            </View>
          ))}
        </View>
      )}
    </View>
  );
}

function NoGymYet() {
  return (
    <View style={styles.card}>
      <Text style={styles.gymName}>You&apos;re not part of a gym yet</Text>
      <Text style={typography.body}>
        Gym owners: create your organization and first gym on the GymNexus web dashboard.
      </Text>
      <Text style={typography.body}>
        Staff and members: open the invitation link your gym sent you (signed in with the invited
        email) to join. Then pull down here to refresh.
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { gap: spacing.xs, marginTop: spacing.lg },
  sectionTitle: { fontSize: 18, fontWeight: "700", color: colors.text, marginTop: spacing.sm },
  card: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.lg,
    gap: spacing.sm,
  },
  cardHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  gymName: { fontSize: 17, fontWeight: "700", color: colors.text, flexShrink: 1 },
  badge: {
    backgroundColor: colors.background,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: spacing.xs,
  },
  badgeText: { fontSize: 12, fontWeight: "700", color: colors.primary },
  suspended: { color: colors.warning, backgroundColor: colors.warningSurface, padding: spacing.sm },
  permissions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  permission: {
    backgroundColor: colors.successSurface,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
  },
  permissionText: { fontSize: 12, color: colors.success },
  footer: { marginTop: "auto", paddingTop: spacing.lg },
  actions: { gap: spacing.sm },
});
