"""Thread-local service binding for automation repo resolution during scaffold."""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator, Optional

_current_service: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "qacopilot_automation_service",
    default=None,
)


def current_automation_service() -> Optional[str]:
    return _current_service.get()


def bind_automation_service(service: Optional[str]) -> contextvars.Token:
    return _current_service.set((service or "").strip() or None)


def unbind_automation_service(token: contextvars.Token) -> None:
    _current_service.reset(token)


@contextmanager
def automation_service_context(service: Optional[str]) -> Iterator[None]:
    token = _current_service.set((service or "").strip() or None)
    try:
        yield
    finally:
        _current_service.reset(token)
