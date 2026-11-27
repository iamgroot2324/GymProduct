"use client";

import { hasPermission } from "@gymnexus/api-client";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { MemberForm } from "@/components/members/MemberForm";
import { Alert, Card } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";

export default function NewMemberPage() {
  const { activeMembership } = useAuth();
  const router = useRouter();
  if (!activeMembership) return null;
  if (!hasPermission(activeMembership, "members:create")) {
    return <Alert tone="warning">Your role cannot register members.</Alert>;
  }
  const gymId = activeMembership.gym.id;

  return (
    <div className="space-y-6">
      <div>
        <Link href="/dashboard/members" className="text-sm text-emerald-700 hover:underline dark:text-emerald-400">
          ← Members
        </Link>
        <h1 className="mt-2 text-2xl font-bold tracking-tight">Register a member</h1>
      </div>
      <Card>
        <MemberForm
          submitLabel="Register member"
          canEditNotes={hasPermission(activeMembership, "members:notes")}
          onSubmit={async (payload) => {
            const created = await api.members.create(gymId, payload);
            router.push(`/dashboard/members/${created.id}`);
          }}
          onCancel={() => router.push("/dashboard/members")}
        />
      </Card>
    </div>
  );
}
