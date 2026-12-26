from app.auth.session import (
    ABSOLUTE_LIFETIME_SECONDS,
    IDLE_TIMEOUT_SECONDS,
    Session,
    is_expired,
    record_activity,
    refresh_access_token,
)


def test_idle_timeout_value() -> None:
    idle_timeout = IDLE_TIMEOUT_SECONDS
    assert idle_timeout == 3600


def test_idle_session_expires() -> None:
    session = Session(created_at=0, last_activity_at=0)
    assert not is_expired(session, now=IDLE_TIMEOUT_SECONDS - 1)
    assert is_expired(session, now=IDLE_TIMEOUT_SECONDS)


def test_refresh_keeps_session_active() -> None:
    session = Session(created_at=0, last_activity_at=0)
    refresh_access_token(session, now=IDLE_TIMEOUT_SECONDS - 1)
    assert not is_expired(session, now=IDLE_TIMEOUT_SECONDS)


def test_active_session_still_ends_at_absolute_lifetime() -> None:
    session = Session(created_at=0, last_activity_at=0)
    record_activity(session, now=ABSOLUTE_LIFETIME_SECONDS - 1)
    assert is_expired(session, now=ABSOLUTE_LIFETIME_SECONDS)
