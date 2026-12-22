import re
import sys
from typing import Any

import structlog


def mask(value: str) -> str:
    return re.sub(r"([^\s@])[^\s@]*@([^\s@]+)", r"\1***@\2", value)


def log(run_id: str, event: str, **values: Any) -> None:
    logger = structlog.wrap_logger(
        structlog.PrintLogger(file=sys.stderr),
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
    )
    logger.info(
        mask(event),
        run_id=run_id,
        **{k: mask(v) if isinstance(v, str) else v for k, v in values.items()},
    )
