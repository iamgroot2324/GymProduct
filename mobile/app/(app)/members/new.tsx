import { useRouter } from "expo-router";

import { api } from "../../../src/auth/session";
import { Screen } from "../../../src/components/Screen";
import { EmptyState } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { MemberForm } from "../../../src/members/MemberForm";

export default function RegisterMemberScreen() {
  const router = useRouter();
  const { gymId, can } = useGym();

  if (!gymId || !can("members:create")) {
    return <EmptyState title="No access" message="Your role cannot register members." />;
  }

  return (
    <Screen edges={["bottom"]}>
      <MemberForm
        canEditNotes={can("members:notes")}
        submitLabel="Register member"
        onSubmit={async (payload) => {
          const member = await api.members.create(gymId, payload);
          router.replace(`/members/${member.id}`);
        }}
      />
    </Screen>
  );
}
