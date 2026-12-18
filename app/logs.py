import logging
import traceback


def log_failure(logger: logging.Logger, where: str, exc: BaseException) -> None:
    """Log the type and the place of an error. Its message may hold personal data or the token."""
    frames = traceback.extract_tb(exc.__traceback__)
    place = " < ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}" for f in frames[:-5:-1])
    logger.error("%s failed: %s at %s", where, type(exc).__name__, place)
