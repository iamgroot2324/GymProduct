import type { Difficulty } from "@gymnexus/api-client";

export const DIFFICULTY_TONE: Record<Difficulty, "success" | "info" | "danger"> = {
  beginner: "success",
  intermediate: "info",
  advanced: "danger",
};
