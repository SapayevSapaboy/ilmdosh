import logging
import traceback


def place_of(exc: BaseException) -> str:
    """The innermost lines of the program, without their contents."""
    frames = traceback.extract_tb(exc.__traceback__)
    return " < ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}" for f in frames[:-5:-1])


class SafeFormatter(logging.Formatter):
    """Libraries log whole errors, and their messages may quote a student."""

    def formatException(self, ei) -> str:  # noqa: N802 - the name of the standard library
        return f"{ei[0].__name__} at {place_of(ei[1])}"

    def format(self, record: logging.LogRecord) -> str:
        record.exc_text = None  # Another handler may have formatted the same error.
        return super().format(record)


def setup_logging(level: str) -> None:
    logging.basicConfig(level=level)
    # The server of the api has its own handlers.
    for name in (None, "uvicorn"):
        for handler in logging.getLogger(name).handlers:
            handler.setFormatter(SafeFormatter("%(levelname)s:%(name)s:%(message)s"))


def log_failure(logger: logging.Logger, where: str, exc: BaseException) -> None:
    """Log the type and the place of an error. Its message may hold personal data or the token."""
    logger.error("%s failed: %s at %s", where, type(exc).__name__, place_of(exc))
