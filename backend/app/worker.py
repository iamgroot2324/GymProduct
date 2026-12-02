"""Celery application (Redis broker).

Run a worker with the beat scheduler (Windows needs the solo pool):
    celery -A app.worker worker --beat --loglevel=info            # macOS / Linux
    celery -A app.worker worker --beat --pool=solo --loglevel=info  # Windows
Production: run `celery -A app.worker beat` once and any number of workers separately.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import Celery
from celery.schedules import crontab
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level, json_logs=settings.environment != "development")
logger = logging.getLogger(__name__)

celery_app = Celery("gymnexus", broker=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # a crashed worker's task is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
    beat_schedule={
        # Reminders are deduplicated, so an hourly run is safe and catches every gym's
        # local morning regardless of time zone.
        "send-reminders": {"task": "gymnexus.run_reminders", "schedule": crontab(minute=5)},
        "reconcile-online-payments": {
            "task": "gymnexus.reconcile_online_payments",
            "schedule": crontab(minute="*/10"),
        },
        # Training reminders: deduplicated; every 15 minutes keeps session reminders timely.
        "training-notifications": {
            "task": "gymnexus.training_notifications",
            "schedule": crontab(minute="*/15"),
        },
        "ai-maintenance": {"task": "gymnexus.ai_maintenance", "schedule": crontab(minute=35)},
        "attendance-maintenance": {
            "task": "gymnexus.attendance_maintenance",
            "schedule": crontab(minute=20),
        },
    },
)

TRANSIENT = (OperationalError, RedisError, ConnectionError, TimeoutError, OSError)


@celery_app.task(
    name="gymnexus.run_reminders",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=5,
)
def run_reminders_task() -> dict[str, Any]:
    from app.jobs import run_reminders

    result = asyncio.run(run_reminders(settings))
    logger.info("Reminders run for %d gym(s)", len(result))
    return result


@celery_app.task(
    name="gymnexus.reconcile_online_payments",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    max_retries=5,
)
def reconcile_online_payments_task() -> dict[str, Any]:
    from app.jobs import reconcile_online_payments

    return asyncio.run(reconcile_online_payments(settings))


@celery_app.task(
    name="gymnexus.attendance_maintenance",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    max_retries=5,
)
def attendance_maintenance_task() -> dict[str, Any]:
    from app.jobs import attendance_maintenance

    return asyncio.run(attendance_maintenance(settings))


@celery_app.task(
    name="gymnexus.training_notifications",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=5,
)
def training_notifications_task() -> dict[str, Any]:
    from app.jobs import training_notifications

    result = asyncio.run(training_notifications(settings))
    logger.info("Training notifications run for %d gym(s)", len(result))
    return result


@celery_app.task(
    name="gymnexus.ai_generate_reply",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    max_retries=3,
)
def ai_generate_reply_task(gym_id: str, user_id: str, message_id: str) -> bool:
    import uuid

    from app.ai.providers import AiProviderError
    from app.jobs import ai_generate_reply

    try:
        return asyncio.run(
            ai_generate_reply(
                settings,
                gym_id=uuid.UUID(gym_id),
                user_id=uuid.UUID(user_id),
                message_id=uuid.UUID(message_id),
            )
        )
    except AiProviderError as exc:  # retryable provider failure (rate limit, timeout, 5xx)
        raise ai_generate_reply_task.retry(exc=exc, countdown=30) from exc


@celery_app.task(
    name="gymnexus.ai_maintenance", autoretry_for=TRANSIENT, retry_backoff=True, max_retries=5
)
def ai_maintenance_task() -> dict[str, Any]:
    from app.jobs import ai_maintenance

    return asyncio.run(ai_maintenance(settings))


@celery_app.task(
    name="gymnexus.knowledge_process_document",
    autoretry_for=TRANSIENT,
    retry_backoff=True,
    max_retries=3,
)
def knowledge_process_document_task(gym_id: str, document_id: str) -> str:
    import uuid

    from app.jobs import knowledge_process_document

    outcome = asyncio.run(
        knowledge_process_document(
            settings, gym_id=uuid.UUID(gym_id), document_id=uuid.UUID(document_id)
        )
    )
    if outcome.retryable:  # embeddings/Qdrant busy or down; the document is marked failed
        raise knowledge_process_document_task.retry(countdown=60)
    return str(outcome.status)


@celery_app.task(
    name="gymnexus.knowledge_delete_vectors",
    autoretry_for=(*TRANSIENT, Exception),
    retry_backoff=True,
    max_retries=8,
)
def knowledge_delete_vectors_task(gym_id: str, document_id: str) -> None:
    import uuid

    from app.jobs import knowledge_delete_vectors

    asyncio.run(
        knowledge_delete_vectors(
            settings, gym_id=uuid.UUID(gym_id), document_id=uuid.UUID(document_id)
        )
    )
