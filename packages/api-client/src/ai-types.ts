// Milestone 6 AI API contract (mirrors backend/app/api/v1/routes/{ai,knowledge,nutrition,
// workout_recommendations,progress_predictions,trainer_assistant,business}.py).

export type AiFeature =
  | "general"
  | "fitness_coach"
  | "workout_recommendation"
  | "progress_prediction"
  | "nutrition"
  | "trainer_assistant"
  | "business_intelligence";

/** Chat features a user can open, with the roles allowed by the API. */
export const AI_CHAT_FEATURES = {
  fitness_coach: { label: "AI Fitness Coach", staffOnly: false },
  nutrition: { label: "AI Nutrition Assistant", staffOnly: false },
  trainer_assistant: { label: "AI Trainer Assistant", staffOnly: true },
  business_intelligence: { label: "Business Insights chat", staffOnly: true },
} as const;
export type AiChatFeature = keyof typeof AI_CHAT_FEATURES;

export interface AiStatus {
  provider: string;
  replies_available: boolean;
  gym_enabled: boolean;
  model: string;
  disclaimer: string;
}

export interface AiConsent {
  ai_enabled: boolean;
  personal_data_enabled: boolean;
  history_enabled: boolean;
  consented_at: string | null;
  withdrawn_at: string | null;
  temporary_retention_hours: number;
}

export interface AiConsentInput {
  ai_enabled: boolean;
  personal_data_enabled?: boolean;
  history_enabled?: boolean;
}

export interface AiSettings {
  enabled: boolean;
  model: string;
  allowed_models: string[];
  monthly_user_limit: number | null;
  monthly_gym_limit: number | null;
  provider: string;
  provider_configured: boolean;
}

export interface AiSettingsInput {
  enabled?: boolean;
  model?: string | null;
  monthly_user_limit?: number | null;
  monthly_gym_limit?: number | null;
}

export interface AiMyUsage {
  period_start: string;
  requests_this_month: number;
  monthly_user_limit: number | null;
}

export interface AiConversation {
  id: string;
  feature: AiFeature;
  title: string | null;
  status: "active" | "archived";
  history_enabled: boolean;
  expires_at: string | null;
  last_message_at: string | null;
  created_at: string;
}

export interface AiCitation {
  citation: number;
  document_id: string;
  title: string;
  page: number | null;
  section: string | null;
  source: string;
}

export interface AiMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: "no_reply" | "reply_pending" | "replied" | "reply_failed" | "completed";
  ai_generated: boolean;
  reply_to_id: string | null;
  model: string | null;
  created_at: string;
  disclaimer: string | null;
  advice_type: "general" | "personalized" | null;
  safety_level: string | null;
  citations: AiCitation[];
}

export interface AiConversationDetail extends AiConversation {
  messages: AiMessage[];
}

// --- Knowledge base ---------------------------------------------------------------------

export type KnowledgeCategory = "exercise" | "workout" | "training" | "nutrition" | "general_fitness";
export type KnowledgeAudience = "members" | "staff";
export type KnowledgeStatus = "pending" | "processing" | "indexed" | "failed";

export interface KnowledgeDocument {
  id: string;
  title: string;
  category: KnowledgeCategory;
  audience: KnowledgeAudience;
  filename: string;
  format: string;
  size_bytes: number;
  status: KnowledgeStatus;
  error_code: string | null;
  attempts: number;
  chunk_count: number;
  page_count: number | null;
  embedding_model: string | null;
  approved: boolean;
  approved_at: string | null;
  indexed_at: string | null;
  searchable: boolean;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeUpload {
  file: Blob;
  filename: string;
  title: string;
  category: KnowledgeCategory;
  audience: KnowledgeAudience;
  confirm_no_personal_data: boolean;
}

export interface KnowledgePassage {
  citation: number;
  source: string;
  document_id: string;
  title: string;
  category: KnowledgeCategory;
  page: number | null;
  section: string | null;
  chunk_index: number;
  score: number;
  text: string;
}

export interface KnowledgeSearchResult {
  results: KnowledgePassage[];
  disclaimer: string;
}

// --- Nutrition profile ------------------------------------------------------------------

export interface NutritionProfile {
  goal: "muscle_building" | "fat_loss" | "general_fitness" | null;
  dietary_pattern: "omnivore" | "vegetarian" | "vegan" | "pescatarian" | "other" | null;
  restrictions: string[];
  allergies: string[];
  dislikes: string[];
  meals_per_day: number | null;
  updated_at?: string | null;
}

// --- Workout recommendations ------------------------------------------------------------

export interface RecommendationInput {
  goal?: string | null;
  experience_level?: "beginner" | "intermediate" | "advanced" | null;
  available_equipment?: string[] | null;
  minutes?: number;
  focus?: string | null;
  current_pain?: boolean;
  days_per_week?: number | null;
}

export interface Prescription {
  exercise_id: string;
  name: string;
  category: string;
  exercise_type: string;
  sets: number;
  reps: string | null;
  duration_minutes: number | null;
  rest_seconds: number;
  suggested_load_kg: string | null;
  progression: string | null;
  substituted_for: string | null;
  reasons: string[];
}

export interface PlanSuggestionSummary {
  plan_id: string;
  name: string;
  goal: string;
  difficulty: string;
  days_per_week: number;
  duration_weeks: number;
  score: number;
  reasons: string[];
}

export interface WorkoutRecommendation {
  ai_generated: boolean;
  engine: string;
  disclaimer: string;
  goal: string;
  level: string;
  personalized: boolean;
  estimated_minutes: number;
  warm_up: string | null;
  cool_down: string | null;
  exercises: Prescription[];
  reasons: string[];
  data_used: string[];
  safety_notes: string[];
  plan_suggestions: PlanSuggestionSummary[];
}

export interface ExerciseAlternatives {
  ai_generated: boolean;
  engine: string;
  disclaimer: string;
  exercise_id: string;
  exercise_name: string;
  alternatives: Array<{
    exercise_id: string;
    name: string;
    category: string;
    equipment: string[];
    similarity: number;
    reasons: string[];
  }>;
}

export interface TrainingRestrictions {
  avoid_categories: string[];
  avoid_exercise_types: string[];
  avoid_exercise_ids: string[];
  max_difficulty: string | null;
  note: string | null;
  updated_at?: string | null;
}

// --- Progress predictions ---------------------------------------------------------------

export interface ForecastMetric {
  key: string;
  name: string;
  unit: string;
  model: "linear_trend" | "baseline";
  trend_per_week: number;
  confidence: "low" | "medium" | "high";
  history: Array<{ period: string; value: number }>;
  forecast: Array<{ period: string; value: number; low: number; high: number }>;
  validation: {
    method: string;
    points: number;
    model_mae: number;
    baseline_mae: number;
    trend_beats_baseline: boolean;
  };
  range_method: string;
  supporting_data: string;
  explanation: string[];
  exercise_id: string | null;
}

export interface ProgressPrediction {
  ai_generated: boolean;
  engine: string;
  disclaimer: string;
  horizon_weeks: number;
  data_summary: Record<string, unknown>;
  consistency: ForecastMetric | null;
  volume: ForecastMetric | null;
  strength: ForecastMetric[];
  goal_progress: Array<{
    goal: string;
    metric: string;
    current: number;
    projected: number;
    target: number | null;
    unit: string;
    explanation: string;
  }>;
  insufficient: string[];
  safety_notes: string[];
}

// --- Trainer assistant ------------------------------------------------------------------

export interface TrainerMemberFacts {
  workouts_last_28: number;
  planned_last_28: number | null;
  adherence_pct: number | null;
  last_workout: string | null;
  active_plan: string | null;
  plan_days_per_week: number | null;
  sessions_missed_28: number;
  sessions_cancelled_28: number;
  weekly_completed: Array<{ week: string; completed: number; planned: number | null }>;
  skipped: Array<{ exercise_id: string; exercise: string; logged: number; skipped: number }>;
  flags: string[];
}

export interface TrainerRoster {
  ai_generated: boolean;
  disclaimer: string;
  generated_for: string;
  summary: string[];
  members: Array<{ member_id: string; name: string; consent: boolean; facts: TrainerMemberFacts | null }>;
}

export interface TrainerMemberSummary {
  ai_generated: boolean;
  disclaimer: string;
  member_id: string;
  name: string;
  facts: TrainerMemberFacts;
  narrative: string[];
  suggestions: Array<{ suggestion: string; evidence: string }>;
  progress: ProgressPrediction;
}

export interface PlanSuggestionInput {
  goal?: string | null;
  experience_level?: string | null;
  available_equipment?: string[] | null;
  minutes?: number;
  days_per_week?: number;
  duration_weeks?: number;
}

export interface PlanDraftSuggestion {
  ai_generated: boolean;
  requires_review: boolean;
  personalized: boolean;
  disclaimer: string;
  reasons: string[];
  /** Same shape as the plan builder's create body; saving creates a DRAFT plan. */
  plan: {
    name: string;
    description: string;
    goal: string;
    difficulty: string;
    duration_weeks: number;
    days_per_week: number;
    trainer_notes: string | null;
    days: Array<{
      title: string;
      is_rest_day: boolean;
      items: Array<{
        exercise_id: string;
        sets: number;
        reps_min: number | null;
        reps_max: number | null;
        rest_seconds: number;
        duration_seconds: number | null;
        load_kg: string | null;
        notes: string | null;
      }>;
    }>;
  };
}

// --- Business intelligence --------------------------------------------------------------

export interface BusinessOverview {
  ai_generated: boolean;
  generated_at: string;
  currency: string;
  months: number;
  period_start: string;
  members: {
    by_status: Record<string, number>;
    new_by_month: Array<{ period: string; new_members: number }>;
  };
  subscriptions: Record<string, number>;
  renewals_by_month: Array<{
    period: string;
    ended: number;
    renewed: number;
    not_renewed: number;
    renewal_rate_pct: number | null;
  }>;
  revenue_by_month: Array<{ period: string; collected: string; payments: number }>;
  payment_methods_90_days: Array<{ method: string; payments: number; collected: string }>;
  attendance: {
    visits_by_week: Array<{ week: string; visits: number }>;
    check_ins_by_hour_90_days: Array<{ hour: number; check_ins: number }>;
    unique_visitors_30_days: number;
  };
  trainers: Array<{
    trainer_id: string;
    trainer: string;
    active_members: number;
    sessions_completed_30_days: number;
    sessions_scheduled_next_7_days: number;
  }>;
  facts: string[];
  estimates: string[];
  insufficient: string[];
  disclaimer: string;
}
