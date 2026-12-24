import logging
import time

from functools import wraps


logger = logging.getLogger(__name__)


SCORING_MAX_ATTEMPTS = 3

SCORING_RETRY_DELAYS = (
    2.0,
    5.0,
)


def retry_scoring_operation(
    operation,
    *,
    error_type,
    args=(),
    kwargs=None,
):

    kwargs = {} if kwargs is None else kwargs

    for attempt in range(
        1,
        SCORING_MAX_ATTEMPTS + 1,
    ):

        try:

            return operation(
                *args,
                **kwargs,
            )

        except error_type as exc:

            if not exc.retryable:

                raise

            if attempt >= SCORING_MAX_ATTEMPTS:

                logger.warning(
                    "Scoring retry exhausted: "
                    "category=%s attempts=%d",
                    exc.category,
                    attempt,
                )

                raise

            delay = SCORING_RETRY_DELAYS[
                attempt - 1
            ]

            logger.warning(
                "Retryable scoring failure: "
                "category=%s attempt=%d "
                "next_delay_seconds=%.1f",
                exc.category,
                attempt,
                delay,
            )

            time.sleep(delay)


def with_scoring_retries(error_type):

    def decorate(operation):

        @wraps(operation)
        def wrapped(*args, **kwargs):

            return retry_scoring_operation(
                operation,
                error_type=error_type,
                args=args,
                kwargs=kwargs,
            )

        return wrapped

    return decorate
