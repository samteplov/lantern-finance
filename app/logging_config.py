import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # httpx/httpcore log the full request URL at INFO, including any Basic
    # Auth credentials embedded in it (e.g. SimpleFIN's access URL) -- keep
    # these at WARNING regardless of the app's own LOG_LEVEL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
