import { useLocalSearchParams, useRouter } from "expo-router";
import { ActivityIndicator, StyleSheet } from "react-native";

import { api } from "../../../../src/auth/session";
import { Screen } from "../../../../src/components/Screen";
import { EmptyState } from "../../../../src/components/ui";
import { useGym } from "../../../../src/gym/GymProvider";
import { MemberForm } from "../../../../src/members/MemberForm";
import { useMember } from "../../../../src/members/useMember";
import { colors, spacing } from "../../../../src/theme";

export default function EditMemberScreen() {
  const { memberId } = useLocalSearchParams<{ memberId: string }>();
  const router = useRouter();
  const { gymId, can } = useGym();
  const { member, error, loading } = useMember(gymId, memberId, false);

  if (!can("members:update")) {
    return <EmptyState title="No access" message="Your role cannot edit members." />;
  }
  if (loading && !member) return <ActivityIndicator style={styles.loading} color={colors.primary} />;
  if (!member || !gymId) return <EmptyState title="Member unavailable" message={error ?? undefined} />;
  const activeGymId = gymId;

  return (
    <Screen edges={["bottom"]}>
      <MemberForm
        // Re-create the form when a different member is loaded.
        key={member.id}
        initial={member}
        canEditNotes={can("members:notes")}
        submitLabel="Save changes"
        onSubmit={async (payload) => {
          await api.members.update(activeGymId, member.id, payload);
          router.back();
        }}
      />
    </Screen>
  );
}

const styles = StyleSheet.create({ loading: { marginTop: spacing.xxl } });
