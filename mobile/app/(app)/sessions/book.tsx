import {
  describeError,
  formatInGymTime,
  type AvailableSlots,
  type BookableTrainer,
} from "@gymnexus/api-client";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, StyleSheet, Text } from "react-native";

import { api } from "../../../src/auth/session";
import { Button } from "../../../src/components/Button";
import { ErrorBanner } from "../../../src/components/ErrorBanner";
import { Screen } from "../../../src/components/Screen";
import { ChipPicker, EmptyState, SectionTitle } from "../../../src/components/ui";
import { useGym } from "../../../src/gym/GymProvider";
import { useMemberAccess } from "../../../src/gym/useMemberAccess";
import { colors, spacing, typography } from "../../../src/theme";

const DURATIONS = [
  { value: "30", label: "30 min" },
  { value: "45", label: "45 min" },
  { value: "60", label: "60 min" },
  { value: "90", label: "90 min" },
] as const;

/** Member booking: trainer, duration, a free time in the next two weeks. */
export default function BookSessionScreen() {
  const router = useRouter();
  const { gymId, activeMembership } = useGym();
  const memberAccess = useMemberAccess();
  const tz = activeMembership?.gym.timezone ?? "UTC";
  const [trainers, setTrainers] = useState<BookableTrainer[] | null>(null);
  const [trainerId, setTrainerId] = useState<string | null>(null);
  const [duration, setDuration] = useState<string>("60");
  const [slots, setSlots] = useState<AvailableSlots | null>(null);
  const [slot, setSlot] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useFocusEffect(
    useCallback(() => {
      if (!gymId || !memberAccess) return;
      api.trainingSessions.bookableTrainers(gymId).then(setTrainers, (loadError: unknown) =>
        setError(describeError(loadError)),
      );
    }, [gymId, memberAccess]),
  );

  useEffect(() => {
    if (!gymId || !trainerId) return;
    let active = true;
    api.trainingSessions.slots(gymId, { trainer_id: trainerId, duration_minutes: Number(duration), step_minutes: 30 }).then(
      (result) => active && setSlots(result),
      (loadError: unknown) => active && setError(describeError(loadError)),
    );
    return () => {
      active = false;
    };
  }, [gymId, trainerId, duration]);

  if (!memberAccess) return <EmptyState title="No access" message="Booking is for member accounts." />;

  async function book() {
    if (!gymId || !trainerId || !slot) return;
    setBusy(true);
    setError(null);
    try {
      await api.trainingSessions.myBook(gymId, { trainer_id: trainerId, starts_at: slot, duration_minutes: Number(duration) });
      router.replace("/sessions");
    } catch (bookError) {
      setError(describeError(bookError));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen edges={["bottom"]}>
      <ErrorBanner message={error} />
      <SectionTitle>Trainer</SectionTitle>
      {trainers === null ? <ActivityIndicator color={colors.primary} /> : null}
      {trainers?.length === 0 ? <Text style={typography.small}>No trainers are taking bookings.</Text> : null}
      {trainers && trainers.length > 0 ? (
        <ChipPicker
          options={trainers.map((t) => ({ value: t.id, label: t.full_name }))}
          value={trainerId}
          onChange={(value) => { setTrainerId(value); setSlot(null); setSlots(null); }}
        />
      ) : null}
      <SectionTitle>Duration</SectionTitle>
      <ChipPicker options={DURATIONS} value={duration} onChange={(value) => { setDuration(value); setSlot(null); setSlots(null); }} />
      {trainerId ? (
        <>
          <SectionTitle>Free times ({tz})</SectionTitle>
          {slots === null ? <ActivityIndicator color={colors.primary} /> : null}
          {slots?.slots.length === 0 ? <Text style={typography.small}>No free times in the next two weeks.</Text> : null}
          {slots && slots.slots.length > 0 ? (
            <ChipPicker
              options={slots.slots.slice(0, 40).map((s) => ({ value: s.starts_at, label: formatInGymTime(s.starts_at, tz) }))}
              value={slot}
              onChange={setSlot}
            />
          ) : null}
        </>
      ) : null}
      <Text style={styles.hint}>Your trainer confirms the booking. You can cancel up to 2 hours before.</Text>
      <Button title="Request session" disabled={!slot} loading={busy} onPress={() => void book()} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  hint: { fontSize: 13, color: colors.textMuted, marginTop: spacing.sm },
});
