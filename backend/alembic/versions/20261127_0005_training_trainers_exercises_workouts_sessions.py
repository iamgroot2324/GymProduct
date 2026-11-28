"""Trainers, exercise library, versioned workout plans, assignments, workout tracking and
personal-training sessions (+ RLS).

* RLS (ENABLED, not forced - same model as 0001-0004): every table is limited to
  app_current_gym_id(). No DELETE policies except trainer availability (replaced wholesale)
  and trainer photos; history is archived/ended/cancelled, never deleted.
  Plan versions/days/items and assignment/session events are append-only (select + insert).
* exercises: rows with gym_id NULL are shared system exercises. Every gym can read them;
  no gym can insert, update or delete them (gym_id = app_current_gym_id() is never true for
  NULL). Gym exercises are tenant-scoped and deactivated rather than deleted.
* ex_trainer_availability_no_overlap / ex_trainer_time_off_no_overlap: a trainer's weekly
  hours (per weekday) and unavailable periods cannot overlap.
* ex_training_sessions_trainer_no_overlap / ex_training_sessions_member_no_overlap:
  EXCLUDE constraints (btree_gist, installed in 0002) so concurrent bookings can never give a
  trainer - or a member - two overlapping non-cancelled sessions.
* workout_plans.draft: the editable working copy (JSON); publishing copies it into the
  append-only version/day/item tables, so published versions are never modified.
* trg_workout_*_guard: completed/abandoned workouts and their exercise/set records are
  immutable (BEFORE UPDATE/INSERT triggers).
* SYSTEM_EXERCISES: common exercises seeded as system rows (deterministic uuid5 ids, so the
  seed is idempotent; tests re-run it after truncating).
* notifications: kind gains the training kinds; audience is 'staff' or 'member'.

Downgrade drops the training tables and removes training notifications, because the
restored constraint cannot represent them.

Revision ID: 0005_training
Revises: 0004_attendance
Create Date: 2026-11-27 17:23:31.824477+00:00

"""
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0005_training'
down_revision: str | None = '0004_attendance'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_NOTIFICATION_KINDS = "'membership_expiring', 'membership_expired', 'invoice_due_soon', 'invoice_overdue', 'payment_failed', 'check_in_denied', 'member_inactive'"
TRAINING_NOTIFICATION_KINDS = "'workout_assigned', 'workout_plan_updated', 'session_booked', 'session_reminder', 'session_rescheduled', 'session_cancelled', 'session_missed', 'session_unconfirmed', 'session_confirmation_requested', 'session_confirmed', 'workout_reminder', 'workout_missed', 'payment_received'"

# table -> commands allowed for the runtime role (all limited to the current gym).
TENANT_POLICIES: dict[str, tuple[str, ...]] = {
    "trainer_profiles": ("select", "insert", "update"),
    "trainer_photos": ("select", "insert", "update", "delete"),
    "trainer_members": ("select", "insert", "update"),
    "trainer_availability": ("select", "insert", "update", "delete"),
    "trainer_time_off": ("select", "insert", "delete"),
    "trainer_status_events": ("select", "insert"),
    "workout_plans": ("select", "insert", "update"),
    "workout_plan_versions": ("select", "insert"),
    "workout_plan_days": ("select", "insert"),
    "workout_plan_items": ("select", "insert"),
    "workout_assignments": ("select", "insert", "update"),
    "workout_assignment_events": ("select", "insert"),
    "workout_logs": ("select", "insert", "update"),
    "workout_exercise_logs": ("select", "insert", "update"),
    "workout_set_logs": ("select", "insert", "update"),
    "training_sessions": ("select", "insert", "update"),
    "training_session_events": ("select", "insert"),
}

_GYM = "gym_id = app_current_gym_id()"


def _policy(table: str, command: str) -> str:
    name = f"{table}_{command}"
    if command == "select" or command == "delete":
        return f"CREATE POLICY {name} ON {table} FOR {command.upper()} USING ({_GYM})"
    if command == "insert":
        return f"CREATE POLICY {name} ON {table} FOR INSERT WITH CHECK ({_GYM})"
    return f"CREATE POLICY {name} ON {table} FOR UPDATE USING ({_GYM}) WITH CHECK ({_GYM})"


UPGRADE_SQL = [
    "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid",
    f"ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid CHECK (kind IN ({OLD_NOTIFICATION_KINDS}, {TRAINING_NOTIFICATION_KINDS}))",
    "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_audience_valid CHECK (audience IN ('staff', 'member'))",
    # Member-audience notifications always belong to one member.
    "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_member_audience_has_member CHECK (audience <> 'member' OR member_id IS NOT NULL)",
    "ALTER TABLE training_sessions ADD CONSTRAINT ex_training_sessions_trainer_no_overlap EXCLUDE USING gist (trainer_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (status <> 'cancelled')",
    "ALTER TABLE training_sessions ADD CONSTRAINT ex_training_sessions_member_no_overlap EXCLUDE USING gist (member_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (status <> 'cancelled')",
    # Weekly hours of one trainer may not overlap on the same weekday (date + time is immutable).
    "ALTER TABLE trainer_availability ADD CONSTRAINT ex_trainer_availability_no_overlap EXCLUDE USING gist (trainer_id WITH =, weekday WITH =, tsrange(DATE '2000-01-03' + start_time, DATE '2000-01-03' + end_time, '[)') WITH &&)",
    "ALTER TABLE trainer_time_off ADD CONSTRAINT ex_trainer_time_off_no_overlap EXCLUDE USING gist (trainer_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)",
    # Finished workouts (completed/abandoned) are history: neither they nor their exercise and
    # set records can change afterwards, whatever the application does.
    """CREATE FUNCTION app_workout_log_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'in_progress' THEN
        RAISE EXCEPTION 'finished workouts cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$""",
    "CREATE TRIGGER trg_workout_logs_guard BEFORE UPDATE ON workout_logs FOR EACH ROW EXECUTE FUNCTION app_workout_log_guard()",
    """CREATE FUNCTION app_workout_exercise_log_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM workout_logs WHERE id = NEW.workout_log_id AND status = 'in_progress') THEN
        RAISE EXCEPTION 'finished workouts cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$""",
    "CREATE TRIGGER trg_workout_exercise_logs_guard BEFORE INSERT OR UPDATE ON workout_exercise_logs FOR EACH ROW EXECUTE FUNCTION app_workout_exercise_log_guard()",
    """CREATE FUNCTION app_workout_set_log_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM workout_exercise_logs e JOIN workout_logs l ON l.id = e.workout_log_id
        WHERE e.id = NEW.exercise_log_id AND l.status = 'in_progress'
    ) THEN
        RAISE EXCEPTION 'finished workouts cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$""",
    "CREATE TRIGGER trg_workout_set_logs_guard BEFORE INSERT OR UPDATE ON workout_set_logs FOR EACH ROW EXECUTE FUNCTION app_workout_set_log_guard()",
    # --- RLS ---
    *[
        statement
        for table, commands in TENANT_POLICIES.items()
        for statement in (
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
            *(_policy(table, command) for command in commands),
        )
    ],
    "ALTER TABLE exercises ENABLE ROW LEVEL SECURITY",
    f"CREATE POLICY exercises_select ON exercises FOR SELECT USING (gym_id IS NULL OR {_GYM})",
    f"CREATE POLICY exercises_insert ON exercises FOR INSERT WITH CHECK ({_GYM})",
    f"CREATE POLICY exercises_update ON exercises FOR UPDATE USING ({_GYM}) WITH CHECK ({_GYM})",
]

DOWNGRADE_SQL = [
    # CASCADE also drops the triggers using them (the tables are dropped afterwards anyway).
    "DROP FUNCTION IF EXISTS app_workout_set_log_guard() CASCADE",
    "DROP FUNCTION IF EXISTS app_workout_exercise_log_guard() CASCADE",
    "DROP FUNCTION IF EXISTS app_workout_log_guard() CASCADE",
    f"DELETE FROM notifications WHERE kind IN ({TRAINING_NOTIFICATION_KINDS}) OR audience <> 'staff'",
    "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_member_audience_has_member",
    "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_audience_valid",
    "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid",
    f"ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid CHECK (kind IN ({OLD_NOTIFICATION_KINDS}))",
]

# --- System exercise seed ---------------------------------------------------------------------

_SEED_NAMESPACE = uuid.UUID("6f1c2b0e-5d1a-4c55-9a43-0d7f3e9b8a10")

# name, category, type, difficulty, target muscles, equipment, sets, reps, rest s, duration s,
# description, instructions
_E = tuple[str, str, str, str, list[str], list[str], int | None, str | None, int | None, int | None, str, list[str]]
_SEED: list[_E] = [
    ("Barbell Bench Press", "chest", "strength", "intermediate", ["pectoralis major", "triceps", "anterior deltoids"], ["barbell", "flat bench"], 4, "6-10", 120, None,
     "Compound horizontal press for chest strength and size.",
     ["Lie on the bench with eyes under the bar and feet flat.", "Grip slightly wider than shoulder width and unrack.", "Lower the bar to mid-chest with control.", "Press up until the arms are straight."]),
    ("Incline Dumbbell Press", "chest", "strength", "intermediate", ["upper pectoralis major", "anterior deltoids", "triceps"], ["dumbbells", "incline bench"], 3, "8-12", 90, None,
     "Incline press emphasising the upper chest.",
     ["Set the bench to 30-45 degrees.", "Start with dumbbells above the chest.", "Lower to the sides of the upper chest.", "Press back up, bringing the dumbbells together."]),
    ("Push-Up", "chest", "strength", "beginner", ["pectoralis major", "triceps", "core"], ["bodyweight"], 3, "10-20", 60, None,
     "Bodyweight horizontal press.",
     ["Hands slightly wider than shoulders, body in a straight line.", "Lower the chest towards the floor.", "Push back up without letting the hips sag."]),
    ("Cable Chest Fly", "chest", "strength", "beginner", ["pectoralis major"], ["cable machine"], 3, "12-15", 60, None,
     "Isolation movement for the chest.",
     ["Set the pulleys at shoulder height and step forward.", "With a slight elbow bend, bring the handles together in front of the chest.", "Return slowly until a stretch is felt."]),
    ("Chest Dip", "chest", "strength", "intermediate", ["lower pectoralis major", "triceps"], ["dip bars"], 3, "6-12", 90, None,
     "Bodyweight press on parallel bars with a forward lean.",
     ["Support yourself on the bars with straight arms.", "Lean slightly forward and lower until the shoulders are just below the elbows.", "Press back up."]),
    ("Deadlift", "back", "strength", "advanced", ["erector spinae", "glutes", "hamstrings", "trapezius"], ["barbell"], 3, "3-6", 180, None,
     "Hip-hinge lift for posterior-chain strength.",
     ["Stand with mid-foot under the bar.", "Hinge and grip the bar just outside the legs.", "Brace, keep the back neutral and push the floor away.", "Lock out the hips, then lower under control."]),
    ("Pull-Up", "back", "strength", "intermediate", ["latissimus dorsi", "biceps", "rhomboids"], ["pull-up bar"], 3, "5-10", 120, None,
     "Vertical bodyweight pull.",
     ["Hang with an overhand grip slightly wider than shoulders.", "Pull until the chin clears the bar.", "Lower to a full hang with control."]),
    ("Lat Pulldown", "back", "strength", "beginner", ["latissimus dorsi", "biceps"], ["cable machine"], 3, "8-12", 90, None,
     "Machine vertical pull.",
     ["Grip the bar wider than shoulders and sit with thighs secured.", "Pull the bar to the upper chest.", "Return slowly to straight arms."]),
    ("Bent-Over Barbell Row", "back", "strength", "intermediate", ["latissimus dorsi", "rhomboids", "rear deltoids"], ["barbell"], 4, "6-10", 120, None,
     "Horizontal pull for upper-back thickness.",
     ["Hinge to about 45 degrees with a neutral back.", "Row the bar to the lower ribs.", "Lower with control."]),
    ("Seated Cable Row", "back", "strength", "beginner", ["rhomboids", "latissimus dorsi", "middle trapezius"], ["cable machine"], 3, "10-12", 90, None,
     "Seated horizontal pull.",
     ["Sit tall with feet on the platform.", "Pull the handle to the abdomen, squeezing the shoulder blades.", "Extend the arms slowly."]),
    ("Single-Arm Dumbbell Row", "back", "strength", "beginner", ["latissimus dorsi", "rhomboids"], ["dumbbell", "flat bench"], 3, "8-12", 60, None,
     "Unilateral row supported on a bench.",
     ["Support one hand and knee on the bench.", "Row the dumbbell towards the hip.", "Lower until the arm is straight."]),
    ("Overhead Press", "shoulders", "strength", "intermediate", ["anterior deltoids", "triceps", "upper trapezius"], ["barbell"], 4, "5-8", 120, None,
     "Standing vertical press.",
     ["Hold the bar at shoulder height, grip just outside the shoulders.", "Brace and press overhead until the arms lock out.", "Lower back to the shoulders."]),
    ("Seated Dumbbell Shoulder Press", "shoulders", "strength", "beginner", ["deltoids", "triceps"], ["dumbbells", "adjustable bench"], 3, "8-12", 90, None,
     "Seated vertical press with dumbbells.",
     ["Sit upright with dumbbells at shoulder height.", "Press up until the arms are straight.", "Lower under control."]),
    ("Lateral Raise", "shoulders", "strength", "beginner", ["lateral deltoids"], ["dumbbells"], 3, "12-15", 60, None,
     "Isolation for the side of the shoulders.",
     ["Stand with dumbbells at your sides.", "Raise the arms out to shoulder height with a slight elbow bend.", "Lower slowly."]),
    ("Face Pull", "shoulders", "strength", "beginner", ["rear deltoids", "rotator cuff", "middle trapezius"], ["cable machine", "rope attachment"], 3, "12-15", 60, None,
     "Rear-shoulder and upper-back pull.",
     ["Set the rope at upper-chest height.", "Pull towards the face, separating the hands.", "Return with control."]),
    ("Reverse Dumbbell Fly", "shoulders", "strength", "beginner", ["rear deltoids", "rhomboids"], ["dumbbells"], 3, "12-15", 60, None,
     "Bent-over raise for the back of the shoulders.",
     ["Hinge forward with a neutral back, dumbbells hanging below the chest.", "Raise the arms out to the sides with a slight elbow bend.", "Lower slowly."]),
    ("Barbell Biceps Curl", "arms", "strength", "beginner", ["biceps brachii", "brachialis"], ["barbell"], 3, "8-12", 60, None,
     "Classic elbow-flexion exercise.",
     ["Stand holding the bar with an underhand grip.", "Curl the bar up keeping the elbows by your sides.", "Lower fully."]),
    ("Hammer Curl", "arms", "strength", "beginner", ["brachialis", "brachioradialis", "biceps"], ["dumbbells"], 3, "10-12", 60, None,
     "Neutral-grip curl.",
     ["Hold dumbbells with palms facing each other.", "Curl up without swinging.", "Lower slowly."]),
    ("Triceps Rope Pushdown", "arms", "strength", "beginner", ["triceps brachii"], ["cable machine", "rope attachment"], 3, "10-15", 60, None,
     "Cable elbow extension.",
     ["Stand facing the high pulley holding the rope.", "Extend the elbows, spreading the rope at the bottom.", "Return until the forearms are just above parallel."]),
    ("Overhead Dumbbell Triceps Extension", "arms", "strength", "beginner", ["triceps brachii (long head)"], ["dumbbell"], 3, "10-12", 60, None,
     "Overhead elbow extension.",
     ["Hold one dumbbell overhead with both hands.", "Lower it behind the head by bending the elbows.", "Extend back up."]),
    ("Close-Grip Bench Press", "arms", "strength", "intermediate", ["triceps", "pectoralis major"], ["barbell", "flat bench"], 3, "6-10", 90, None,
     "Bench press variation emphasising the triceps.",
     ["Grip the bar about shoulder width.", "Lower to the lower chest with elbows close to the body.", "Press up."]),
    ("Barbell Back Squat", "legs", "strength", "intermediate", ["quadriceps", "glutes", "adductors"], ["barbell", "squat rack"], 4, "5-8", 150, None,
     "Fundamental lower-body strength exercise.",
     ["Bar on the upper back, feet about shoulder width.", "Brace and sit down between the hips until thighs are at least parallel.", "Drive back up keeping the chest up."]),
    ("Goblet Squat", "legs", "strength", "beginner", ["quadriceps", "glutes"], ["dumbbell or kettlebell"], 3, "10-12", 60, None,
     "Front-loaded squat suitable for beginners.",
     ["Hold the weight at the chest.", "Squat down keeping the torso upright.", "Stand back up."]),
    ("Romanian Deadlift", "legs", "strength", "intermediate", ["hamstrings", "glutes", "erector spinae"], ["barbell"], 3, "8-10", 90, None,
     "Hip hinge focused on the hamstrings.",
     ["Stand holding the bar at the hips.", "Push the hips back, lowering the bar along the legs with a neutral back.", "Return by driving the hips forward."]),
    ("Walking Lunge", "legs", "strength", "beginner", ["quadriceps", "glutes"], ["dumbbells (optional)"], 3, "10-12", 60, None,
     "Alternating forward lunges.",
     ["Step forward and lower until both knees are about 90 degrees.", "Push through the front heel into the next step.", "Alternate legs."]),
    ("Leg Press", "legs", "strength", "beginner", ["quadriceps", "glutes"], ["leg press machine"], 3, "10-12", 90, None,
     "Machine lower-body press.",
     ["Sit with feet shoulder width on the platform.", "Lower the platform until the knees are about 90 degrees.", "Press back without locking the knees hard."]),
    ("Leg Curl", "legs", "strength", "beginner", ["hamstrings"], ["leg curl machine"], 3, "10-15", 60, None,
     "Machine knee flexion.",
     ["Adjust the pad above the heels.", "Curl the legs as far as comfortable.", "Return slowly."]),
    ("Standing Calf Raise", "legs", "strength", "beginner", ["gastrocnemius", "soleus"], ["calf raise machine or step"], 3, "12-20", 45, None,
     "Ankle plantar flexion for the calves.",
     ["Stand with the balls of the feet on the edge.", "Rise onto the toes as high as possible.", "Lower until a stretch is felt."]),
    ("Hip Thrust", "legs", "strength", "intermediate", ["glutes", "hamstrings"], ["barbell", "flat bench"], 3, "8-12", 90, None,
     "Hip extension emphasising the glutes.",
     ["Upper back against the bench, bar over the hips.", "Drive the hips up until the body is straight from shoulders to knees.", "Lower with control."]),
    ("Plank", "core", "strength", "beginner", ["rectus abdominis", "transverse abdominis", "obliques"], ["bodyweight"], 3, None, 45, 45,
     "Isometric core hold.",
     ["Forearms under shoulders, body in a straight line.", "Brace the abdomen and squeeze the glutes.", "Hold without letting the hips sag."]),
    ("Side Plank", "core", "strength", "beginner", ["obliques", "gluteus medius"], ["bodyweight"], 3, None, 30, 30,
     "Lateral isometric core hold.",
     ["Lie on one side, forearm under the shoulder.", "Lift the hips so the body forms a straight line.", "Hold, then switch sides."]),
    ("Hanging Knee Raise", "core", "strength", "intermediate", ["rectus abdominis", "hip flexors"], ["pull-up bar"], 3, "10-15", 60, None,
     "Hanging hip and trunk flexion.",
     ["Hang from the bar.", "Raise the knees towards the chest without swinging.", "Lower slowly."]),
    ("Cable Crunch", "core", "strength", "beginner", ["rectus abdominis"], ["cable machine", "rope attachment"], 3, "12-15", 60, None,
     "Weighted trunk flexion.",
     ["Kneel facing the high pulley holding the rope by your head.", "Crunch down, bringing the elbows towards the thighs.", "Return slowly."]),
    ("Dead Bug", "core", "strength", "beginner", ["transverse abdominis", "rectus abdominis"], ["bodyweight"], 3, "8-12", 45, None,
     "Controlled anti-extension core exercise.",
     ["Lie on your back, arms up and knees at 90 degrees.", "Lower the opposite arm and leg while keeping the lower back down.", "Return and alternate sides."]),
    ("Russian Twist", "core", "strength", "beginner", ["obliques"], ["weight plate (optional)"], 3, "16-20", 45, None,
     "Seated trunk rotation.",
     ["Sit leaning back slightly with feet on or off the floor.", "Rotate the torso side to side.", "Keep the chest up."]),
    ("Treadmill Run", "cardio", "cardio", "beginner", ["quadriceps", "hamstrings", "calves", "heart and lungs"], ["treadmill"], 1, None, 0, 1200,
     "Steady-state running or brisk walking.",
     ["Start at an easy pace to warm up.", "Hold a steady pace you can sustain.", "Cool down at an easy pace."]),
    ("Stationary Bike", "cardio", "cardio", "beginner", ["quadriceps", "glutes", "heart and lungs"], ["stationary bike"], 1, None, 0, 1200,
     "Low-impact cycling.",
     ["Adjust the seat so the knee is slightly bent at the bottom.", "Pedal at a steady cadence.", "Adjust resistance as directed."]),
    ("Rowing Machine", "cardio", "cardio", "intermediate", ["back", "legs", "heart and lungs"], ["rowing machine"], 1, None, 0, 900,
     "Full-body cardio on the rower.",
     ["Drive with the legs, then lean back slightly and pull the handle to the ribs.", "Return arms, torso, then legs.", "Keep a steady rhythm."]),
    ("Jump Rope", "cardio", "cardio", "beginner", ["calves", "heart and lungs"], ["jump rope"], 3, None, 60, 120,
     "Skipping for conditioning.",
     ["Hold the handles at hip height.", "Turn the rope with the wrists and jump just high enough to clear it.", "Land softly on the balls of the feet."]),
    ("Elliptical Trainer", "cardio", "cardio", "beginner", ["legs", "heart and lungs"], ["elliptical machine"], 1, None, 0, 1200,
     "Low-impact cardio machine.",
     ["Stand upright holding the handles.", "Move at a steady pace.", "Adjust resistance as directed."]),
    ("Burpee", "full_body", "plyometric", "intermediate", ["full body"], ["bodyweight"], 3, "10-15", 60, None,
     "Squat, plank and jump combined.",
     ["Squat and place the hands on the floor.", "Jump the feet back into a plank.", "Jump the feet forward and jump up."]),
    ("Kettlebell Swing", "full_body", "strength", "intermediate", ["glutes", "hamstrings", "core", "shoulders"], ["kettlebell"], 3, "15-20", 60, None,
     "Explosive hip hinge.",
     ["Hinge and hike the kettlebell between the legs.", "Snap the hips forward to swing it to chest height.", "Let it fall back into the next hinge."]),
    ("Thruster", "full_body", "strength", "intermediate", ["quadriceps", "glutes", "shoulders", "triceps"], ["barbell or dumbbells"], 3, "8-12", 90, None,
     "Front squat into an overhead press.",
     ["Hold the weight at the shoulders.", "Squat down.", "Drive up and press the weight overhead in one movement."]),
    ("Farmer's Carry", "full_body", "strength", "beginner", ["forearms", "trapezius", "core"], ["dumbbells or kettlebells"], 3, None, 60, 40,
     "Loaded carry for grip and trunk stability.",
     ["Pick up heavy weights at your sides.", "Walk tall with short, controlled steps.", "Set the weights down with a neutral back."]),
    ("Mountain Climber", "full_body", "cardio", "beginner", ["core", "shoulders", "hip flexors"], ["bodyweight"], 3, None, 30, 30,
     "Running knees-to-chest from a plank.",
     ["Start in a high plank.", "Drive one knee towards the chest, then switch quickly.", "Keep the hips level."]),
    ("Hip Flexor Stretch", "legs", "stretching", "beginner", ["hip flexors", "quadriceps"], ["mat"], 2, None, 15, 30,
     "Kneeling stretch for the front of the hip.",
     ["Kneel on one knee with the other foot in front.", "Shift the hips forward until a stretch is felt.", "Hold, then switch sides."]),
    ("Cat-Cow", "back", "mobility", "beginner", ["spinal erectors", "abdominals"], ["mat"], 2, "8-10", 15, None,
     "Gentle spinal mobility drill.",
     ["Start on hands and knees.", "Round the back towards the ceiling, then let it dip while lifting the chest.", "Move slowly with the breath."]),
    ("Single-Leg Balance", "legs", "balance", "beginner", ["ankle stabilisers", "gluteus medius"], ["bodyweight"], 2, None, 15, 30,
     "Static balance drill.",
     ["Stand on one leg with a slight knee bend.", "Hold steady, using support if needed.", "Switch legs."]),
]

SYSTEM_EXERCISES: list[dict[str, Any]] = [
    {
        "id": uuid.uuid5(_SEED_NAMESPACE, name.lower()),
        "gym_id": None,
        "name": name,
        "name_key": name.lower(),
        "description": description,
        "category": category,
        "target_muscles": muscles,
        "equipment": equipment,
        "exercise_type": exercise_type,
        "difficulty": difficulty,
        "instructions": steps,
        "default_sets": sets,
        "default_reps": reps,
        "default_rest_seconds": rest,
        "default_duration_seconds": duration,
        "media_url": None,
        "is_active": True,
    }
    for (name, category, exercise_type, difficulty, muscles, equipment, sets, reps, rest,
         duration, description, steps) in _SEED
]


def system_exercises_table() -> sa.Table:
    return sa.table(
        "exercises",
        sa.column("id", sa.Uuid()),
        sa.column("gym_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("name_key", sa.String()),
        sa.column("description", sa.Text()),
        sa.column("category", sa.String()),
        sa.column("target_muscles", postgresql.JSONB()),
        sa.column("equipment", postgresql.JSONB()),
        sa.column("exercise_type", sa.String()),
        sa.column("difficulty", sa.String()),
        sa.column("instructions", postgresql.JSONB()),
        sa.column("default_sets", sa.Integer()),
        sa.column("default_reps", sa.String()),
        sa.column("default_rest_seconds", sa.Integer()),
        sa.column("default_duration_seconds", sa.Integer()),
        sa.column("media_url", sa.String()),
        sa.column("is_active", sa.Boolean()),
    )


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('exercises',
    sa.Column('gym_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('name_key', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('category', sa.String(length=20), nullable=False),
    sa.Column('target_muscles', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('equipment', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('exercise_type', sa.String(length=20), nullable=False),
    sa.Column('difficulty', sa.String(length=20), nullable=False),
    sa.Column('instructions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('default_sets', sa.Integer(), nullable=True),
    sa.Column('default_reps', sa.String(length=20), nullable=True),
    sa.Column('default_rest_seconds', sa.Integer(), nullable=True),
    sa.Column('default_duration_seconds', sa.Integer(), nullable=True),
    sa.Column('media_url', sa.String(length=500), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("category IN ('chest', 'back', 'shoulders', 'arms', 'legs', 'core', 'cardio', 'full_body')", name=op.f('ck_exercises_category_valid')),
    sa.CheckConstraint("difficulty IN ('beginner', 'intermediate', 'advanced')", name=op.f('ck_exercises_difficulty_valid')),
    sa.CheckConstraint("exercise_type IN ('strength', 'cardio', 'mobility', 'plyometric', 'stretching', 'balance')", name=op.f('ck_exercises_type_valid')),
    sa.CheckConstraint("media_url IS NULL OR media_url LIKE 'https://%'", name=op.f('ck_exercises_media_url_https')),
    sa.CheckConstraint('default_rest_seconds IS NULL OR default_rest_seconds BETWEEN 0 AND 900', name=op.f('ck_exercises_default_rest_range')),
    sa.CheckConstraint('default_sets IS NULL OR default_sets BETWEEN 1 AND 20', name=op.f('ck_exercises_default_sets_range')),
    sa.CheckConstraint('name_key = lower(btrim(name))', name=op.f('ck_exercises_name_key_consistent')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_exercises_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_exercises_gym_id_gyms'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_exercises'))
    )
    op.create_index('ix_exercises_category', 'exercises', ['category'], unique=False)
    op.create_index('uq_exercises_gym_id_name_key', 'exercises', ['gym_id', 'name_key'], unique=True, postgresql_where=sa.text('gym_id IS NOT NULL'))
    op.create_index('uq_exercises_system_name_key', 'exercises', ['name_key'], unique=True, postgresql_where=sa.text('gym_id IS NULL'))
    op.create_table('trainer_profiles',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('membership_id', sa.Uuid(), nullable=True),
    sa.Column('invitation_id', sa.Uuid(), nullable=True),
    sa.Column('full_name', sa.String(length=120), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('phone', sa.String(length=32), nullable=True),
    sa.Column('specializations', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('qualifications', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('experience_years', sa.Integer(), nullable=True),
    sa.Column('bio', sa.String(length=1000), nullable=True),
    sa.Column('employment_status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('joining_date', sa.Date(), nullable=True),
    sa.Column('has_photo', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("employment_status IN ('active', 'suspended', 'inactive')", name=op.f('ck_trainer_profiles_status_valid')),
    sa.CheckConstraint('email = lower(email)', name=op.f('ck_trainer_profiles_email_lowercase')),
    sa.CheckConstraint('experience_years IS NULL OR experience_years BETWEEN 0 AND 70', name=op.f('ck_trainer_profiles_experience_range')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_trainer_profiles_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_profiles_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['invitation_id'], ['staff_invitations.id'], name=op.f('fk_trainer_profiles_invitation_id_staff_invitations'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['membership_id'], ['gym_memberships.id'], name=op.f('fk_trainer_profiles_membership_id_gym_memberships'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trainer_profiles')),
    sa.UniqueConstraint('gym_id', 'email', name=op.f('uq_trainer_profiles_gym_id_email')),
    sa.UniqueConstraint('membership_id', name=op.f('uq_trainer_profiles_membership_id'))
    )
    op.create_index('ix_trainer_profiles_gym_id_employment_status', 'trainer_profiles', ['gym_id', 'employment_status'], unique=False)
    op.create_table('trainer_availability',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('weekday', sa.Integer(), nullable=False),
    sa.Column('start_time', sa.Time(), nullable=False),
    sa.Column('end_time', sa.Time(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('end_time > start_time', name=op.f('ck_trainer_availability_end_after_start')),
    sa.CheckConstraint('weekday BETWEEN 1 AND 7', name=op.f('ck_trainer_availability_weekday_range')),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_availability_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_trainer_availability_trainer_id_trainer_profiles'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trainer_availability')),
    sa.UniqueConstraint('trainer_id', 'weekday', 'start_time', name=op.f('uq_trainer_availability_trainer_id_weekday_start_time'))
    )
    op.create_index(op.f('ix_trainer_availability_trainer_id'), 'trainer_availability', ['trainer_id'], unique=False)
    op.create_table('trainer_time_off',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('ends_at > starts_at', name=op.f('ck_trainer_time_off_ends_after_start')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_trainer_time_off_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_time_off_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_trainer_time_off_trainer_id_trainer_profiles'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trainer_time_off'))
    )
    op.create_index('ix_trainer_time_off_trainer_id_starts_at', 'trainer_time_off', ['trainer_id', 'starts_at'], unique=False)
    op.create_table('trainer_status_events',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('from_status', sa.String(length=20), nullable=True),
    sa.Column('to_status', sa.String(length=20), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("to_status IN ('active', 'suspended', 'inactive')", name=op.f('ck_trainer_status_events_to_status_valid')),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_trainer_status_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_status_events_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_trainer_status_events_trainer_id_trainer_profiles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trainer_status_events'))
    )
    op.create_index('ix_trainer_status_events_trainer_id', 'trainer_status_events', ['trainer_id'], unique=False)
    op.create_table('trainer_members',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='active', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_reason', sa.String(length=300), nullable=True),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'ended')", name=op.f('ck_trainer_members_status_valid')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_trainer_members_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_members_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_trainer_members_member_id_members'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_trainer_members_trainer_id_trainer_profiles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trainer_members'))
    )
    op.create_index('ix_trainer_members_gym_id_member_id', 'trainer_members', ['gym_id', 'member_id'], unique=False)
    op.create_index('uq_trainer_members_active_pair', 'trainer_members', ['trainer_id', 'member_id'], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table('trainer_photos',
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('content_type', sa.String(length=30), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("content_type IN ('image/jpeg', 'image/png', 'image/webp')", name=op.f('ck_trainer_photos_content_type_valid')),
    sa.CheckConstraint('size_bytes > 0', name=op.f('ck_trainer_photos_size_positive')),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_trainer_photos_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_trainer_photos_trainer_id_trainer_profiles'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('trainer_id', name=op.f('pk_trainer_photos'))
    )
    op.create_index(op.f('ix_trainer_photos_gym_id'), 'trainer_photos', ['gym_id'], unique=False)
    op.create_table('training_sessions',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=15), server_default='scheduled', nullable=False),
    sa.Column('notes', sa.String(length=1000), nullable=True),
    sa.Column('outside_availability', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('override_reason', sa.String(length=300), nullable=True),
    sa.Column('cancel_reason', sa.String(length=300), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('confirmed_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("ends_at - starts_at BETWEEN interval '15 minutes' AND interval '4 hours'", name=op.f('ck_training_sessions_duration_range')),
    sa.CheckConstraint("status <> 'cancelled' OR cancel_reason IS NOT NULL", name=op.f('ck_training_sessions_cancel_has_reason')),
    sa.CheckConstraint("status IN ('scheduled', 'completed', 'cancelled', 'no_show')", name=op.f('ck_training_sessions_status_valid')),
    sa.CheckConstraint('NOT outside_availability OR override_reason IS NOT NULL', name=op.f('ck_training_sessions_override_has_reason')),
    sa.CheckConstraint('ends_at > starts_at', name=op.f('ck_training_sessions_ends_after_start')),
    sa.ForeignKeyConstraint(['confirmed_by_user_id'], ['users.id'], name=op.f('fk_training_sessions_confirmed_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_training_sessions_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_training_sessions_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_training_sessions_member_id_members'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_training_sessions_trainer_id_trainer_profiles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_training_sessions'))
    )
    op.create_index('ix_training_sessions_gym_id_starts_at', 'training_sessions', ['gym_id', 'starts_at'], unique=False)
    op.create_index('ix_training_sessions_member_id_starts_at', 'training_sessions', ['member_id', 'starts_at'], unique=False)
    op.create_index('ix_training_sessions_trainer_id_starts_at', 'training_sessions', ['trainer_id', 'starts_at'], unique=False)
    op.create_table('workout_plans',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('goal', sa.String(length=30), nullable=False),
    sa.Column('difficulty', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='draft', nullable=False),
    sa.Column('current_version', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('draft', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('revision', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('owner_trainer_id', sa.Uuid(), nullable=True),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name=op.f('ck_workout_plans_status_valid')),
    sa.CheckConstraint('current_version >= 0', name=op.f('ck_workout_plans_version_not_negative')),
    sa.CheckConstraint("goal IN ('muscle_building', 'weight_management', 'strength', 'endurance', 'general_fitness', 'rehabilitation_support')", name=op.f('ck_workout_plans_goal_valid')),
    sa.CheckConstraint("difficulty IN ('beginner', 'intermediate', 'advanced')", name=op.f('ck_workout_plans_difficulty_valid')),
    sa.CheckConstraint("status <> 'draft' OR (current_version = 0 AND draft IS NOT NULL)", name=op.f('ck_workout_plans_draft_status_consistent')),
    sa.CheckConstraint("status = 'draft' OR current_version >= 1", name=op.f('ck_workout_plans_published_has_version')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_workout_plans_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_plans_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_trainer_id'], ['trainer_profiles.id'], name=op.f('fk_workout_plans_owner_trainer_id_trainer_profiles'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_plans'))
    )
    op.create_index('ix_workout_plans_gym_id_status', 'workout_plans', ['gym_id', 'status'], unique=False)
    op.create_table('training_session_events',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_training_session_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_training_session_events_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id'], ['training_sessions.id'], name=op.f('fk_training_session_events_session_id_training_sessions'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_training_session_events'))
    )
    op.create_index('ix_training_session_events_session_id', 'training_session_events', ['session_id'], unique=False)
    op.create_table('workout_plan_versions',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('goal', sa.String(length=30), nullable=False),
    sa.Column('difficulty', sa.String(length=20), nullable=False),
    sa.Column('duration_weeks', sa.Integer(), nullable=False),
    sa.Column('days_per_week', sa.Integer(), nullable=False),
    sa.Column('trainer_notes', sa.Text(), nullable=True),
    sa.Column('custom_for_member_id', sa.Uuid(), nullable=True),
    sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("difficulty IN ('beginner', 'intermediate', 'advanced')", name=op.f('ck_workout_plan_versions_difficulty_valid')),
    sa.CheckConstraint("goal IN ('muscle_building', 'weight_management', 'strength', 'endurance', 'general_fitness', 'rehabilitation_support')", name=op.f('ck_workout_plan_versions_goal_valid')),
    sa.CheckConstraint('days_per_week BETWEEN 1 AND 7', name=op.f('ck_workout_plan_versions_days_range')),
    sa.CheckConstraint('duration_weeks BETWEEN 1 AND 52', name=op.f('ck_workout_plan_versions_duration_range')),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], name=op.f('fk_workout_plan_versions_created_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['custom_for_member_id'], ['members.id'], name=op.f('fk_workout_plan_versions_custom_for_member_id_members'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_plan_versions_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['plan_id'], ['workout_plans.id'], name=op.f('fk_workout_plan_versions_plan_id_workout_plans'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_plan_versions')),
    sa.UniqueConstraint('plan_id', 'version', name=op.f('uq_workout_plan_versions_plan_id_version'))
    )
    op.create_table('workout_assignments',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('trainer_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='active', nullable=False),
    sa.Column('status_reason', sa.String(length=300), nullable=True),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('end_date', sa.Date(), nullable=False),
    sa.Column('instructions', sa.String(length=2000), nullable=True),
    sa.Column('assigned_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('personal', 'general')", name=op.f('ck_workout_assignments_kind_valid')),
    sa.CheckConstraint("status = 'active' OR status_reason IS NOT NULL", name=op.f('ck_workout_assignments_inactive_has_reason')),
    sa.CheckConstraint("status IN ('active', 'paused', 'ended')", name=op.f('ck_workout_assignments_status_valid')),
    sa.CheckConstraint('end_date >= start_date', name=op.f('ck_workout_assignments_dates_ordered')),
    sa.ForeignKeyConstraint(['assigned_by_user_id'], ['users.id'], name=op.f('fk_workout_assignments_assigned_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_assignments_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_workout_assignments_member_id_members'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['plan_id'], ['workout_plans.id'], name=op.f('fk_workout_assignments_plan_id_workout_plans'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['plan_version_id'], ['workout_plan_versions.id'], name=op.f('fk_workout_assignments_plan_version_id_workout_plan_versions'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer_profiles.id'], name=op.f('fk_workout_assignments_trainer_id_trainer_profiles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_assignments'))
    )
    op.create_index('ix_workout_assignments_gym_id_member_id', 'workout_assignments', ['gym_id', 'member_id'], unique=False)
    op.create_index('ix_workout_assignments_gym_id_trainer_id', 'workout_assignments', ['gym_id', 'trainer_id'], unique=False)
    op.create_index('uq_workout_assignments_open_member', 'workout_assignments', ['member_id'], unique=True, postgresql_where=sa.text("status IN ('active', 'paused')"))
    op.create_table('workout_plan_days',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('version_id', sa.Uuid(), nullable=False),
    sa.Column('day_number', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('notes', sa.String(length=1000), nullable=True),
    sa.Column('is_rest_day', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('day_number BETWEEN 1 AND 7', name=op.f('ck_workout_plan_days_day_range')),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_plan_days_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['version_id'], ['workout_plan_versions.id'], name=op.f('fk_workout_plan_days_version_id_workout_plan_versions'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_plan_days')),
    sa.UniqueConstraint('version_id', 'day_number', name=op.f('uq_workout_plan_days_version_id_day_number'))
    )
    op.create_table('workout_assignment_events',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('assignment_id', sa.Uuid(), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_workout_assignment_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['assignment_id'], ['workout_assignments.id'], name=op.f('fk_workout_assignment_events_assignment_id_workout_assignments'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_assignment_events_gym_id_gyms'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_assignment_events'))
    )
    op.create_index('ix_workout_assignment_events_assignment_id', 'workout_assignment_events', ['assignment_id'], unique=False)
    op.create_table('workout_logs',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('assignment_id', sa.Uuid(), nullable=False),
    sa.Column('day_id', sa.Uuid(), nullable=False),
    sa.Column('workout_date', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=15), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('notes', sa.String(length=2000), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name=op.f('ck_workout_logs_completed_has_time')),
    sa.CheckConstraint("status IN ('in_progress', 'completed', 'abandoned')", name=op.f('ck_workout_logs_status_valid')),
    sa.ForeignKeyConstraint(['assignment_id'], ['workout_assignments.id'], name=op.f('fk_workout_logs_assignment_id_workout_assignments'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['day_id'], ['workout_plan_days.id'], name=op.f('fk_workout_logs_day_id_workout_plan_days'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_logs_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_workout_logs_member_id_members'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_logs'))
    )
    op.create_index('ix_workout_logs_gym_id_member_id_workout_date', 'workout_logs', ['gym_id', 'member_id', 'workout_date'], unique=False)
    op.create_index('uq_workout_logs_day_per_date', 'workout_logs', ['assignment_id', 'day_id', 'workout_date'], unique=True, postgresql_where=sa.text("status <> 'abandoned'"))
    op.create_index('uq_workout_logs_one_in_progress', 'workout_logs', ['member_id'], unique=True, postgresql_where=sa.text("status = 'in_progress'"))
    op.create_table('workout_plan_items',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('day_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('exercise_id', sa.Uuid(), nullable=False),
    sa.Column('exercise_name', sa.String(length=120), nullable=False),
    sa.Column('sets', sa.Integer(), nullable=False),
    sa.Column('reps_min', sa.Integer(), nullable=True),
    sa.Column('reps_max', sa.Integer(), nullable=True),
    sa.Column('load_kg', sa.Numeric(precision=7, scale=2), nullable=True),
    sa.Column('rest_seconds', sa.Integer(), server_default=sa.text('60'), nullable=False),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('notes', sa.String(length=500), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('duration_seconds IS NULL OR duration_seconds BETWEEN 1 AND 14400', name=op.f('ck_workout_plan_items_duration_range')),
    sa.CheckConstraint('load_kg IS NULL OR load_kg BETWEEN 0 AND 1000', name=op.f('ck_workout_plan_items_load_range')),
    sa.CheckConstraint('position BETWEEN 1 AND 50', name=op.f('ck_workout_plan_items_position_range')),
    sa.CheckConstraint('reps_max IS NULL OR (reps_min IS NOT NULL AND reps_max BETWEEN reps_min AND 500)', name=op.f('ck_workout_plan_items_reps_max_range')),
    sa.CheckConstraint('reps_min IS NOT NULL OR duration_seconds IS NOT NULL', name=op.f('ck_workout_plan_items_reps_or_duration')),
    sa.CheckConstraint('reps_min IS NULL OR (reps_min BETWEEN 1 AND 500)', name=op.f('ck_workout_plan_items_reps_min_range')),
    sa.CheckConstraint('rest_seconds BETWEEN 0 AND 900', name=op.f('ck_workout_plan_items_rest_range')),
    sa.CheckConstraint('sets BETWEEN 1 AND 20', name=op.f('ck_workout_plan_items_sets_range')),
    sa.ForeignKeyConstraint(['day_id'], ['workout_plan_days.id'], name=op.f('fk_workout_plan_items_day_id_workout_plan_days'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['exercise_id'], ['exercises.id'], name=op.f('fk_workout_plan_items_exercise_id_exercises'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_plan_items_gym_id_gyms'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_plan_items')),
    sa.UniqueConstraint('day_id', 'position', name=op.f('uq_workout_plan_items_day_id_position'))
    )
    op.create_index(op.f('ix_workout_plan_items_day_id'), 'workout_plan_items', ['day_id'], unique=False)
    op.create_table('workout_exercise_logs',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('workout_log_id', sa.Uuid(), nullable=False),
    sa.Column('plan_item_id', sa.Uuid(), nullable=False),
    sa.Column('exercise_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=True),
    sa.Column('skip_reason', sa.String(length=300), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("status IS NULL OR status IN ('completed', 'skipped')", name=op.f('ck_workout_exercise_logs_status_valid')),
    sa.ForeignKeyConstraint(['exercise_id'], ['exercises.id'], name=op.f('fk_workout_exercise_logs_exercise_id_exercises'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_exercise_logs_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['plan_item_id'], ['workout_plan_items.id'], name=op.f('fk_workout_exercise_logs_plan_item_id_workout_plan_items'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['workout_log_id'], ['workout_logs.id'], name=op.f('fk_workout_exercise_logs_workout_log_id_workout_logs'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_exercise_logs')),
    sa.UniqueConstraint('workout_log_id', 'plan_item_id', name=op.f('uq_workout_exercise_logs_workout_log_id_plan_item_id'))
    )
    op.create_index('ix_workout_exercise_logs_gym_id_exercise_id', 'workout_exercise_logs', ['gym_id', 'exercise_id'], unique=False)
    op.create_table('workout_set_logs',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('exercise_log_id', sa.Uuid(), nullable=False),
    sa.Column('set_number', sa.Integer(), nullable=False),
    sa.Column('reps', sa.Integer(), nullable=True),
    sa.Column('weight_kg', sa.Numeric(precision=7, scale=2), nullable=True),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('duration_seconds IS NULL OR duration_seconds BETWEEN 0 AND 14400', name=op.f('ck_workout_set_logs_duration_range')),
    sa.CheckConstraint('reps IS NULL OR reps BETWEEN 0 AND 1000', name=op.f('ck_workout_set_logs_reps_range')),
    sa.CheckConstraint('set_number BETWEEN 1 AND 50', name=op.f('ck_workout_set_logs_set_number_range')),
    sa.CheckConstraint('weight_kg IS NULL OR weight_kg BETWEEN 0 AND 1000', name=op.f('ck_workout_set_logs_weight_range')),
    sa.ForeignKeyConstraint(['exercise_log_id'], ['workout_exercise_logs.id'], name=op.f('fk_workout_set_logs_exercise_log_id_workout_exercise_logs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_workout_set_logs_gym_id_gyms'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_set_logs')),
    sa.UniqueConstraint('exercise_log_id', 'set_number', name=op.f('uq_workout_set_logs_exercise_log_id_set_number'))
    )
    op.add_column('notifications', sa.Column('audience', sa.String(length=10), server_default='staff', nullable=False))
    op.add_column('notifications', sa.Column('recipient_user_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_notifications_recipient_user_id_users'), 'notifications', 'users', ['recipient_user_id'], ['id'], ondelete='CASCADE')
    op.create_index('ix_notifications_gym_id_member_id', 'notifications', ['gym_id', 'member_id'], unique=False)
    op.create_index('ix_notifications_recipient_user_id_created_at', 'notifications', ['recipient_user_id', 'created_at'], unique=False)
    # ### end Alembic commands ###
    for statement in UPGRADE_SQL:
        op.execute(statement)
    op.bulk_insert(system_exercises_table(), SYSTEM_EXERCISES)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
    # Policies and EXCLUDE constraints are dropped with their tables below.
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_notifications_recipient_user_id_created_at', table_name='notifications', if_exists=True)
    op.drop_index('ix_notifications_gym_id_member_id', table_name='notifications', if_exists=True)
    op.drop_constraint(op.f('fk_notifications_recipient_user_id_users'), 'notifications', type_='foreignkey')
    op.drop_column('notifications', 'recipient_user_id')
    op.drop_column('notifications', 'audience')
    op.drop_table('workout_set_logs')
    op.drop_index('ix_workout_exercise_logs_gym_id_exercise_id', table_name='workout_exercise_logs')
    op.drop_table('workout_exercise_logs')
    op.drop_index(op.f('ix_workout_plan_items_day_id'), table_name='workout_plan_items')
    op.drop_table('workout_plan_items')
    op.drop_index('uq_workout_logs_one_in_progress', table_name='workout_logs', postgresql_where=sa.text("status = 'in_progress'"))
    op.drop_index('uq_workout_logs_day_per_date', table_name='workout_logs', postgresql_where=sa.text("status <> 'abandoned'"))
    op.drop_index('ix_workout_logs_gym_id_member_id_workout_date', table_name='workout_logs')
    op.drop_table('workout_logs')
    op.drop_index('ix_workout_assignment_events_assignment_id', table_name='workout_assignment_events')
    op.drop_table('workout_assignment_events')
    op.drop_table('workout_plan_days')
    op.drop_index('uq_workout_assignments_open_member', table_name='workout_assignments', postgresql_where=sa.text("status IN ('active', 'paused')"))
    op.drop_index('ix_workout_assignments_gym_id_trainer_id', table_name='workout_assignments')
    op.drop_index('ix_workout_assignments_gym_id_member_id', table_name='workout_assignments')
    op.drop_table('workout_assignments')
    op.drop_table('workout_plan_versions')
    op.drop_index('ix_training_session_events_session_id', table_name='training_session_events')
    op.drop_table('training_session_events')
    op.drop_index('ix_workout_plans_gym_id_status', table_name='workout_plans')
    op.drop_table('workout_plans')
    op.drop_index('ix_training_sessions_trainer_id_starts_at', table_name='training_sessions')
    op.drop_index('ix_training_sessions_member_id_starts_at', table_name='training_sessions')
    op.drop_index('ix_training_sessions_gym_id_starts_at', table_name='training_sessions')
    op.drop_table('training_sessions')
    op.drop_index(op.f('ix_trainer_photos_gym_id'), table_name='trainer_photos')
    op.drop_table('trainer_photos')
    op.drop_index('uq_trainer_members_active_pair', table_name='trainer_members', postgresql_where=sa.text("status = 'active'"))
    op.drop_index('ix_trainer_members_gym_id_member_id', table_name='trainer_members')
    op.drop_table('trainer_members')
    op.drop_index('ix_trainer_status_events_trainer_id', table_name='trainer_status_events', if_exists=True)
    op.drop_table('trainer_status_events', if_exists=True)
    op.drop_index('ix_trainer_time_off_trainer_id_starts_at', table_name='trainer_time_off', if_exists=True)
    op.drop_table('trainer_time_off', if_exists=True)
    op.drop_index(op.f('ix_trainer_availability_trainer_id'), table_name='trainer_availability')
    op.drop_table('trainer_availability')
    op.drop_index('ix_trainer_profiles_gym_id_employment_status', table_name='trainer_profiles')
    op.drop_table('trainer_profiles')
    op.drop_index('uq_exercises_system_name_key', table_name='exercises', postgresql_where=sa.text('gym_id IS NULL'))
    op.drop_index('uq_exercises_gym_id_name_key', table_name='exercises', postgresql_where=sa.text('gym_id IS NOT NULL'))
    op.drop_index('ix_exercises_category', table_name='exercises')
    op.drop_table('exercises')
    # ### end Alembic commands ###
