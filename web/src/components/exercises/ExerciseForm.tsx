"use client";

import {
  DIFFICULTY_LABELS,
  EXERCISE_CATEGORY_LABELS,
  EXERCISE_TYPE_LABELS,
  describeError,
  isApiError,
  isSafeMediaUrl,
  type Difficulty,
  type Exercise,
  type ExerciseCategory,
  type ExerciseCreate,
  type ExerciseType,
} from "@gymnexus/api-client";
import { useState, type FormEvent } from "react";

import { Alert, Button, SelectField, TextAreaField, TextField } from "@/components/ui";

const options = <T extends string>(labels: Record<T, string>) =>
  (Object.entries(labels) as [T, string][]).map(([value, label]) => ({ value, label }));

const splitList = (value: string) => value.split(",").map((s) => s.trim()).filter(Boolean);
const toNumber = (value: string) => (value.trim() === "" ? null : Number(value));

/** Create/edit form for a gym exercise. The API validates everything again. */
export function ExerciseForm({ initial, submitLabel, onSubmit }: {
  initial?: Exercise;
  submitLabel: string;
  onSubmit: (body: ExerciseCreate) => Promise<void>;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [category, setCategory] = useState<ExerciseCategory>(initial?.category ?? "chest");
  const [type, setType] = useState<ExerciseType>(initial?.exercise_type ?? "strength");
  const [difficulty, setDifficulty] = useState<Difficulty>(initial?.difficulty ?? "beginner");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [muscles, setMuscles] = useState((initial?.target_muscles ?? []).join(", "));
  const [equipment, setEquipment] = useState((initial?.equipment ?? []).join(", "));
  const [instructions, setInstructions] = useState((initial?.instructions ?? []).join("\n"));
  const [sets, setSets] = useState(initial?.default_sets?.toString() ?? "");
  const [reps, setReps] = useState(initial?.default_reps ?? "");
  const [rest, setRest] = useState(initial?.default_rest_seconds?.toString() ?? "");
  const [duration, setDuration] = useState(initial?.default_duration_seconds?.toString() ?? "");
  const [mediaUrl, setMediaUrl] = useState(initial?.media_url ?? "");
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setFieldErrors({});
    if (mediaUrl.trim() && !isSafeMediaUrl(mediaUrl.trim())) {
      setFieldErrors({ media_url: "Use a public https:// link (no IP addresses, local hosts or credentials)." });
      return;
    }
    setBusy(true);
    try {
      await onSubmit({
        name,
        category,
        exercise_type: type,
        difficulty,
        description: description.trim() || null,
        target_muscles: splitList(muscles),
        equipment: splitList(equipment),
        instructions: instructions.split("\n").map((s) => s.trim()).filter(Boolean),
        default_sets: toNumber(sets),
        default_reps: reps.trim() || null,
        default_rest_seconds: toNumber(rest),
        default_duration_seconds: toNumber(duration),
        media_url: mediaUrl.trim() || null,
      });
    } catch (err) {
      if (isApiError(err) && err.details) {
        const mapped: Record<string, string> = {};
        for (const d of err.details) if (d.field) mapped[d.field.replace(/^body\./, "").split(".")[0]] = d.message;
        setFieldErrors(mapped);
      }
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-5" noValidate>
      {error && <Alert tone="error">{error}</Alert>}
      <TextField label="Name" name="name" required maxLength={120} value={name}
        onChange={(e) => setName(e.target.value)} error={fieldErrors.name} />
      <div className="grid gap-4 sm:grid-cols-3">
        <SelectField label="Muscle group" name="category" value={category} options={options(EXERCISE_CATEGORY_LABELS)}
          onChange={(e) => setCategory(e.target.value as ExerciseCategory)} error={fieldErrors.category} />
        <SelectField label="Type" name="exercise_type" value={type} options={options(EXERCISE_TYPE_LABELS)}
          onChange={(e) => setType(e.target.value as ExerciseType)} error={fieldErrors.exercise_type} />
        <SelectField label="Difficulty" name="difficulty" value={difficulty} options={options(DIFFICULTY_LABELS)}
          onChange={(e) => setDifficulty(e.target.value as Difficulty)} error={fieldErrors.difficulty} />
      </div>
      <TextAreaField label="Description" name="description" rows={2} maxLength={2000} value={description}
        onChange={(e) => setDescription(e.target.value)} error={fieldErrors.description} />
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Target muscles" name="target_muscles" hint="Comma separated" value={muscles}
          onChange={(e) => setMuscles(e.target.value)} error={fieldErrors.target_muscles} />
        <TextField label="Equipment" name="equipment" hint="Comma separated, e.g. barbell, flat bench" value={equipment}
          onChange={(e) => setEquipment(e.target.value)} error={fieldErrors.equipment} />
      </div>
      <TextAreaField label="Instructions" name="instructions" rows={5} hint="One step per line (max 20)." value={instructions}
        onChange={(e) => setInstructions(e.target.value)} error={fieldErrors.instructions} />
      <div className="grid gap-4 sm:grid-cols-4">
        <TextField label="Sets" name="default_sets" type="number" min={1} max={20} value={sets}
          onChange={(e) => setSets(e.target.value)} error={fieldErrors.default_sets} />
        <TextField label="Reps" name="default_reps" placeholder="8-12" value={reps}
          onChange={(e) => setReps(e.target.value)} error={fieldErrors.default_reps} />
        <TextField label="Rest (seconds)" name="default_rest_seconds" type="number" min={0} max={900} value={rest}
          onChange={(e) => setRest(e.target.value)} error={fieldErrors.default_rest_seconds} />
        <TextField label="Duration (seconds)" name="default_duration_seconds" type="number" min={1} max={14400}
          hint="Timed exercises" value={duration}
          onChange={(e) => setDuration(e.target.value)} error={fieldErrors.default_duration_seconds} />
      </div>
      <TextField label="Image or video link" name="media_url" type="url" placeholder="https://…" value={mediaUrl}
        hint="Optional public https link." onChange={(e) => setMediaUrl(e.target.value)} error={fieldErrors.media_url} />
      <div className="flex justify-end">
        <Button type="submit" loading={busy}>{submitLabel}</Button>
      </div>
    </form>
  );
}

export const DIFFICULTY_TONES = { beginner: "green", intermediate: "blue", advanced: "red" } as const;
