"use client";

import {
  DIFFICULTY_LABELS,
  WORKOUT_GOAL_LABELS,
  prescription,
  type PlanContent,
} from "@gymnexus/api-client";
import Link from "next/link";

import { Alert, Badge, Card } from "@/components/ui";

/** Read-only rendering of a plan's content (a draft or a published version). */
export function PlanContentView({ content }: { content: PlanContent }) {
  return (
    <div className="space-y-4">
      {content.disclaimer && <Alert tone="warning">{content.disclaimer}</Alert>}
      <Card>
        <div className="flex flex-wrap gap-2">
          <Badge tone="blue">{WORKOUT_GOAL_LABELS[content.goal]}</Badge>
          <Badge tone="neutral">{DIFFICULTY_LABELS[content.difficulty]}</Badge>
          <Badge tone="neutral">{content.duration_weeks} weeks</Badge>
          <Badge tone="neutral">{content.days_per_week} training days / week</Badge>
        </div>
        {content.description && <p className="mt-3 text-sm whitespace-pre-line">{content.description}</p>}
        {content.trainer_notes && (
          <p className="mt-3 text-sm whitespace-pre-line text-zinc-600 dark:text-zinc-400">
            <span className="font-medium">Trainer notes: </span>{content.trainer_notes}
          </p>
        )}
      </Card>
      {content.days.length === 0 && <p className="text-sm text-zinc-500">No workout days yet.</p>}
      {content.days.map((day) => (
        <Card key={day.key} title={`Day ${day.day_number} · ${day.title}`}
          description={day.is_rest_day ? "Rest / recovery day" : undefined}>
          {day.notes && <p className="mb-3 text-sm whitespace-pre-line text-zinc-600 dark:text-zinc-400">{day.notes}</p>}
          {!day.is_rest_day && day.items.length === 0 && <p className="text-sm text-zinc-500">No exercises.</p>}
          <ol className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
            {day.items.map((item) => (
              <li key={item.key} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
                <span>
                  <span className="mr-2 text-zinc-400">{item.position}.</span>
                  <Link href={`/dashboard/exercises/${item.exercise.id}`} className="font-medium hover:underline">
                    {item.exercise.name}
                  </Link>
                  {item.exercise.is_active === false && <span className="ml-2"><Badge tone="amber">Archived exercise</Badge></span>}
                  {item.notes && <span className="block text-xs text-zinc-500">{item.notes}</span>}
                </span>
                <span className="text-zinc-600 dark:text-zinc-400">{prescription(item)}</span>
              </li>
            ))}
          </ol>
        </Card>
      ))}
    </div>
  );
}
