
import logging
import threading
import time

from guidance_jobs import (
    claim_guidance_job,
    finish_guidance_job,
    cleanup_friend_guidance_history,
)

logger = logging.getLogger(__name__)

_worker_thread = None
_worker_lock = threading.Lock()
_stop_event = threading.Event()
_wake_event = threading.Event()

FRIEND_HISTORY_CLEANUP_INTERVAL = 300.0


def process_next_job(processor):
    job = claim_guidance_job()

    if job is None:
        return False

    try:
        output = processor(job)

        action_result = None

        if isinstance(output, dict):
            answer = output.get("answer")
            action_result = output.get("action_result")
        else:
            answer = output

        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(
                "Guidance returned an empty response."
            )

        if not finish_guidance_job(
            job["id"],
            answer=answer,
            action_result=action_result,
        ):
            raise RuntimeError(
                "Unable to record job completion."
            )

        logger.info(
            "Guidance job completed: %s",
            job["id"],
        )

    except Exception:
        logger.exception(
            "Guidance job failed: %s",
            job["id"],
        )

        finish_guidance_job(
            job["id"],
            error=(
                "Guidance could not complete your request. "
                "Please try again."
            ),
        )

    return True


def worker_loop(processor):
    logger.info("Guidance background worker started.")

    next_cleanup = time.monotonic()

    while not _stop_event.is_set():

        now = time.monotonic()

        if now >= next_cleanup:

            next_cleanup = (
                now + FRIEND_HISTORY_CLEANUP_INTERVAL
            )

            try:
                deleted = cleanup_friend_guidance_history()

                if deleted:
                    logger.info(
                        "Expired friend Guidance records removed: %s",
                        deleted,
                    )

            except Exception:
                logger.exception(
                    "Friend Guidance history cleanup failed."
                )

        try:
            processed = process_next_job(processor)

            if processed:
                continue

        except Exception:
            logger.exception(
                "Guidance worker encountered an error."
            )

        _wake_event.wait(timeout=2.0)
        _wake_event.clear()

    logger.info("Guidance background worker stopped.")


def start_guidance_worker(processor):
    global _worker_thread

    if not callable(processor):
        raise TypeError("A Guidance processor is required.")

    with _worker_lock:
        if (
            _worker_thread is not None
            and _worker_thread.is_alive()
        ):
            return False

        _stop_event.clear()

        _worker_thread = threading.Thread(
            target=worker_loop,
            args=(processor,),
            name="legacy-guidance-worker",
            daemon=True,
        )

        _worker_thread.start()

        return True


def wake_guidance_worker():
    _wake_event.set()


def stop_guidance_worker():
    _stop_event.set()
    _wake_event.set()


def guidance_worker_running():
    return (
        _worker_thread is not None
        and _worker_thread.is_alive()
    )
