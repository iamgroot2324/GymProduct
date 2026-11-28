"use client";

import {
  DIFFICULTY_LABELS,
  EXERCISE_CATEGORY_LABELS,
  EXERCISE_TYPE_LABELS,
  exerciseRecommendation,
  hasPermission,
  type Difficulty,
  type ExerciseCategory,
  type ExerciseFilters,
  type ExerciseListParams,
  type ExerciseType,
} from "@gymnexus/api-client";
import Link from "next/link";
import { useEffect, useState } from "react";

import { DIFFICULTY_TONES } from "@/components/exercises/ExerciseForm";
import { Alert, Badge, Card, FullPageSpinner, Pagination, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApiData } from "@/lib/use-api-data";

const PAGE_SIZE = 24;
const selectClass =
  "rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

export default function ExercisesPage() {
  const { activeMembership } = useAuth();
  const gymId = activeMembership?.gym.id ?? "";
  const canRead = hasPermission(activeMembership, "exercises:read");
  const canManage = hasPermission(activeMembership, "exercises:manage");

  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState<ExerciseCategory | "">("");
  const [equipment, setEquipment] = useState("");
  const [difficulty, setDifficulty] = useState<Difficulty | "">("");
  const [type, setType] = useState<ExerciseType | "">("");
  const [source, setSource] = useState<NonNullable<ExerciseFilters["source"]>>("all");
  const [archived, setArchived] = useState(false);
  const [sort, setSort] = useState<NonNullable<ExerciseListParams["sort"]>>("name");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const filters: Omit<ExerciseFilters, "category"> = {
    q: q || undefined,
    equipment: equipment || undefined,
    difficulty: difficulty || undefined,
    exercise_type: type || undefined,
    source,
    include_archived: archived || undefined,
  };
  const params: ExerciseListParams = { ...filters, category: category || undefined, sort, limit: PAGE_SIZE, offset };
  const list = useApiData(canRead ? `exercises:${gymId}:${JSON.stringify(params)}` : null, () =>
    api.exercises.list(gymId, params),
  );
  const facets = useApiData(canRead ? `exercise-facets:${gymId}:${JSON.stringify(filters)}` : null, () =>
    api.exercises.facets(gymId, filters),
  );

  if (!activeMembership) return null;
  if (!canRead) return <Alert tone="warning">Your role does not include access to the exercise library.</Alert>;

  const counts = new Map(facets.data?.categories.map((c) => [c.category, c.count]));
  const allCount = facets.data?.categories.reduce((sum, c) => sum + c.count, 0);
  const reset = <T,>(setter: (value: T) => void) => (value: T) => { setter(value); setOffset(0); };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Exercise library</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Shared GymNexus exercises plus your gym&apos;s own. Shared exercises are read-only.
          </p>
        </div>
        {canManage && (
          <Link href="/dashboard/exercises/new"
            className="inline-flex items-center rounded-md bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700">
            Add exercise
          </Link>
        )}
      </div>

      <nav aria-label="Muscle groups" className="flex flex-wrap gap-2">
        {([["", "All"], ...Object.entries(EXERCISE_CATEGORY_LABELS)] as [ExerciseCategory | "", string][]).map(([value, label]) => (
          <button key={value || "all"} type="button" aria-pressed={category === value}
            onClick={() => reset(setCategory)(value)}
            className={cx(
              "rounded-full border px-3 py-1 text-sm",
              category === value
                ? "border-emerald-600 bg-emerald-600 text-white"
                : "border-zinc-300 bg-white hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800",
            )}>
            {label}
            <span className="ml-1 opacity-70">{value ? counts.get(value) ?? 0 : allCount ?? ""}</span>
          </button>
        ))}
      </nav>

      <Card>
        <div className="flex flex-wrap gap-3">
          <label className="min-w-56 flex-1">
            <span className="sr-only">Search exercises</span>
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)}
              placeholder="Search name or target muscle…"
              className="w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          </label>
          <label>
            <span className="sr-only">Equipment</span>
            <select value={equipment} className={selectClass} onChange={(e) => reset(setEquipment)(e.target.value)}>
              <option value="">Any equipment</option>
              {facets.data?.equipment.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Difficulty</span>
            <select value={difficulty} className={selectClass} onChange={(e) => reset(setDifficulty)(e.target.value as Difficulty | "")}>
              <option value="">Any difficulty</option>
              {Object.entries(DIFFICULTY_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Type</span>
            <select value={type} className={selectClass} onChange={(e) => reset(setType)(e.target.value as ExerciseType | "")}>
              <option value="">Any type</option>
              {Object.entries(EXERCISE_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label>
            <span className="sr-only">Source</span>
            <select value={source} className={selectClass}
              onChange={(e) => reset(setSource)(e.target.value as NonNullable<ExerciseFilters["source"]>)}>
              <option value="all">All exercises</option>
              <option value="gym">Our exercises</option>
              <option value="system">Shared library</option>
            </select>
          </label>
          <label>
            <span className="sr-only">Sort by</span>
            <select value={sort} className={selectClass} onChange={(e) => setSort(e.target.value as NonNullable<ExerciseListParams["sort"]>)}>
              <option value="name">Name A–Z</option>
              <option value="-name">Name Z–A</option>
              <option value="difficulty">Easiest first</option>
              <option value="-difficulty">Hardest first</option>
              <option value="-created_at">Recently added</option>
            </select>
          </label>
          {canManage && (
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={archived} onChange={(e) => reset(setArchived)(e.target.checked)} />
              Show archived
            </label>
          )}
        </div>

        <div className="mt-5">
          {list.error && <Alert tone="error">{list.error}</Alert>}
          {list.loading && !list.data ? (
            <FullPageSpinner label="Loading exercises…" />
          ) : list.data && list.data.items.length === 0 ? (
            <p className="py-10 text-center text-sm text-zinc-500">No exercises match these filters.</p>
          ) : (
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {list.data?.items.map((e) => (
                <li key={e.id}>
                  <Link href={`/dashboard/exercises/${e.id}`}
                    className="block h-full rounded-lg border border-zinc-200 p-4 hover:border-emerald-500 dark:border-zinc-800">
                    <p className="font-medium">{e.name}</p>
                    <p className="text-xs text-zinc-500">
                      {EXERCISE_CATEGORY_LABELS[e.category]} · {EXERCISE_TYPE_LABELS[e.exercise_type]}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      <Badge tone={DIFFICULTY_TONES[e.difficulty]}>{DIFFICULTY_LABELS[e.difficulty]}</Badge>
                      <Badge tone={e.source === "system" ? "neutral" : "blue"}>{e.source === "system" ? "Shared" : "Gym"}</Badge>
                      {!e.is_active && <Badge tone="amber">Archived</Badge>}
                    </div>
                    <p className="mt-2 text-xs text-zinc-600 dark:text-zinc-400">{exerciseRecommendation(e)}</p>
                    {e.equipment.length > 0 && <p className="mt-1 text-xs text-zinc-500">{e.equipment.join(", ")}</p>}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
        {list.data && (
          <div className="mt-4">
            <Pagination total={list.data.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
          </div>
        )}
      </Card>
    </div>
  );
}
