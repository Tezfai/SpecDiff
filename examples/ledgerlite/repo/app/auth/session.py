"""Web session lifetime."""

import secrets
from dataclasses import dataclass

IDLE_TIMEOUT_SECONDS = 3600
ABSOLUTE_LIFETIME_SECONDS = 43200


@dataclass
class Session:
    created_at: float
    last_activity_at: float


def record_activity(session: Session, now: float) -> None:
    session.last_activity_at = now


def refresh_access_token(session: Session, now: float) -> str:
    session.last_activity_at = now
    return secrets.token_urlsafe(32)


def is_expired(session: Session, now: float) -> bool:
    idle = now - session.last_activity_at
    age = now - session.created_at
    return idle >= IDLE_TIMEOUT_SECONDS or age >= ABSOLUTE_LIFETIME_SECONDS
