"""Hand AI reply work to the existing Celery worker (Milestone 6).

The API never calls the LLM inside a request: it stores the user's message (status
reply_pending) and enqueues `gymnexus.ai_generate_reply`. Enqueueing is best effort - if
the broker is unreachable the message stays pending and the error is logged, so the user's
request still succeeds. Tests replace `app.state.ai_dispatcher` to run replies inline.
"""

from __future__ import annotations

import logging
import uuid

from anyio import to_thread

logger = logging.getLogger(__name__)


async def dispatch_ai_reply(gym_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
    try:
        from app.worker import celery_app

        await to_thread.run_sync(
            lambda: celery_app.send_task(
                "gymnexus.ai_generate_reply", args=[str(gym_id), str(user_id), str(message_id)]
            )
        )
    except Exception:  # broker down: the message stays pending; never fail the request
        logger.exception("Could not enqueue AI reply job")
