from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import (
    ai,
    attendance,
    audit,
    auth,
    business,
    exercises,
    finance,
    gyms,
    health,
    inbox,
    invitations,
    invoices,
    knowledge,
    members,
    nutrition,
    onboarding,
    payments,
    plans,
    progress_predictions,
    staff,
    subscriptions,
    trainer_assistant,
    trainers,
    training_sessions,
    workout_assignments,
    workout_plans,
    workout_recommendations,
    workout_tracking,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(onboarding.router)
api_router.include_router(gyms.router)
api_router.include_router(staff.router)
api_router.include_router(invitations.gym_router)
api_router.include_router(invitations.public_router)
api_router.include_router(audit.router)
api_router.include_router(members.router)
api_router.include_router(plans.router)
api_router.include_router(subscriptions.router)
api_router.include_router(invoices.router)
api_router.include_router(payments.router)
api_router.include_router(payments.public_router)
api_router.include_router(finance.router)
api_router.include_router(attendance.router)
api_router.include_router(trainers.router)
api_router.include_router(exercises.router)
api_router.include_router(workout_plans.router)
api_router.include_router(workout_assignments.router)
api_router.include_router(workout_tracking.router)
api_router.include_router(training_sessions.router)
api_router.include_router(inbox.router)
api_router.include_router(ai.router)
api_router.include_router(knowledge.router)
api_router.include_router(workout_recommendations.router)
api_router.include_router(progress_predictions.router)
api_router.include_router(nutrition.router)
api_router.include_router(trainer_assistant.router)
api_router.include_router(business.router)
