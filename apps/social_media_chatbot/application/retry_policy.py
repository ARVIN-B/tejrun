import random


RETRY_BASE_SECONDS = 5
RETRY_MAX_SECONDS = 120
TELEGRAM_MODEL_RETRIES = 10
TELEGRAM_MODEL_RETRY_DELAY_SECONDS = 30


def retry_delay(failed_attempt: int) -> float:
    """Exponential backoff with jitter for an unbounded retry sequence."""
    exponent = min(max(int(failed_attempt), 0), 5)
    ceiling = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2**exponent))
    return random.uniform(ceiling / 2, ceiling)
