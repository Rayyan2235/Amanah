import logging
from functools import cache

APP_LOGGER = "amanah"


@cache
def _configure() -> logging.Logger:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger(APP_LOGGER)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return root


def get_logger(name: str) -> logging.Logger:
    """Never log raw appeal text, phone numbers or secrets."""
    return _configure().getChild(name)
