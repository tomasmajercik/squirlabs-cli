"""Global options set by the top-level callback (--as-me, --env)."""

import os
from dataclasses import dataclass


@dataclass
class State:
    env: str | None = None
    as_me: bool = False


state = State()


def as_me() -> bool:
    return state.as_me or os.environ.get("SQR_AS_ME") == "1"
