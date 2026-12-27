from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from specdiff.config import Settings
from specdiff.main import create_app
from specdiff.models.embedding import OpenAIEmbedder
from specdiff.models.openai import OpenAIProvider
from specdiff.services import create_checker, create_judge, create_meaning


def test_healthz_reports_liveness() -> None:
    response = TestClient(create_app(Settings(environment="test"))).get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(("environment", "status"), [("local", 200), ("production", 404)])
def test_api_schema_is_hidden_in_production(
    environment: str, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECDIFF_ENVIRONMENT", environment)
    client = TestClient(create_app())

    assert client.get("/openapi.json").status_code == status
    assert client.get("/docs").status_code == status


def test_invalid_environment_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECDIFF_ENVIRONMENT", "prod")

    with pytest.raises(ValidationError):
        create_app()


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECDIFF_CLASSIFIER", "openai")
    monkeypatch.setenv("SPECDIFF_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("SPECDIFF_OPENAI_MONTHLY_LIMIT_USD", "5")


def test_no_model_is_used_unless_one_is_chosen(paid: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SPECDIFF_CLASSIFIER")
    assert create_judge(Settings()) is None


@pytest.mark.usefixtures("paid")
def test_paid_calls_have_the_chosen_limits() -> None:
    judge = create_judge(Settings())

    assert judge is not None
    assert isinstance(judge.provider, OpenAIProvider)
    assert (judge.limits.monthly_usd, judge.limits.calls_per_comparison) == (
        Decimal(5),
        20,
    )


@pytest.mark.usefixtures("paid")
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OPENAI_API_KEY", ""),
        ("OPENAI_MONTHLY_LIMIT_USD", None),
        ("OPENAI_MONTHLY_LIMIT_USD", "0"),
        ("OPENAI_MONTHLY_LIMIT_USD", "Infinity"),
        ("CLASSIFIER_CALLS_PER_COMPARISON", "0"),
    ],
)
def test_paid_calls_need_a_key_and_limits(
    name: str, value: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if value is None:
        monkeypatch.delenv(f"SPECDIFF_{name}")
    else:
        monkeypatch.setenv(f"SPECDIFF_{name}", value)

    with pytest.raises(ValidationError) as error:
        create_app()
    assert "test-key" not in str(error.value)


@pytest.mark.usefixtures("paid")
def test_search_by_meaning_is_off_until_chosen_and_shares_the_monthly_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert create_meaning(Settings()) is None
    monkeypatch.delenv("SPECDIFF_CLASSIFIER")
    monkeypatch.setenv("SPECDIFF_EMBEDDER", "openai")
    meaning = create_meaning(Settings())
    assert meaning is not None
    assert isinstance(meaning.embedder, OpenAIEmbedder)
    assert meaning.monthly_usd == Decimal(5)
    for name in ("OPENAI_API_KEY", "OPENAI_MONTHLY_LIMIT_USD"):
        with monkeypatch.context() as patch:
            patch.delenv(f"SPECDIFF_{name}")
            with pytest.raises(ValidationError, match="SPECDIFF_EMBEDDER=openai also needs"):
                Settings()


@pytest.mark.usefixtures("paid")
def test_files_are_not_sent_until_that_is_chosen_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whoever allowed questions about requirements has not allowed sending code."""
    assert create_checker(Settings()) is None
    monkeypatch.delenv("SPECDIFF_CLASSIFIER")
    monkeypatch.setenv("SPECDIFF_CHECKER", "openai")
    checker = create_checker(Settings())
    assert checker is not None
    assert isinstance(checker.provider, OpenAIProvider)
    assert (checker.limits.monthly_usd, checker.limits.calls_per_comparison) == (Decimal(5), 100)
    monkeypatch.delenv("SPECDIFF_OPENAI_MONTHLY_LIMIT_USD")
    with pytest.raises(ValidationError, match="SPECDIFF_CHECKER=openai also needs"):
        Settings()
