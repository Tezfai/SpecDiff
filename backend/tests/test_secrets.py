import pytest

from specdiff.ingest.secrets import may_hold_secret

KEY_LINE = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj\n"


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "app/.env.production",
        "prod.env",
        "certs/server.pem",
        "deploy/ID_RSA",
        "home/.npmrc",
        "config/secrets.yaml",
        "app-secrets.json",
        "credentials",
        "gcp-service-account-prod.json",
        "infra/terraform.tfstate",
    ],
)
def test_files_that_usually_hold_secrets_are_left_out(path: str) -> None:
    assert may_hold_secret(path, "nothing special\n")


@pytest.mark.parametrize(
    "text",
    [
        "-----BEGIN RSA PRIVATE KEY-----\n",
        "-----BEGIN PRIVATE KEY-----\n",
        KEY_LINE * 2,
        "aws = AKIA" + "ABCDEFGHIJKLMNOP",
        "x ghp_" + "a1" * 18,
        'client = Client("sk-' + "a1b2" * 6 + '")',
        "eyJhbGciOiJIUzI1" + ".eyJzdWIiOiIxMjM0" + ".abc-DEF_123",
        "postgresql://app:hunter22@db.example/app",
        "amqp://app:passwords@queue",
        'password = "h4rd2gue55"',
        "Log in with password: 'h4rd2gue55'.",
        "DB_PASSWORD=h4rd2gue55\n",
        '{"apiKey": "8f14e45fceea167a5a36"}',
        "  api-token: 8f14e45fceea167a5a36  # the real one\n",
        "$secret => 'correct7horse',",
    ],
)
def test_text_that_looks_like_a_secret_is_left_out(text: str) -> None:
    assert may_hold_secret("app/main.py", f"import os\n{text}\nx = 1\n")


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".env.example", "KEY=replace-me\n"),
        ("config/secrets.example.yaml", "key: replace-me\n"),
        ("app/secret_santa.py", "def draw(names): ...\n"),
        ("app/tokens.py", "token = new_token(length=32)\nTOKEN_LIFETIME = 3600\n"),
        ("app/login.py", "if password != user.password:\n    raise WrongPassword\n"),
        ("app/login.py", "password: str = Field(min_length=12)\n"),
        ("docs/login.md", "Passwords have at least 12 characters. A token: see chapter 4.\n"),
        ("docs/links.md", "https://example.com/a:b and user@example.com\n"),
        ("app/config.py", 'url = f"postgresql://{user}:{password}@{host}/app"\n'),
        (
            "docs/start.md",
            "Use postgresql://scott:tiger@localhost or redis://user:password@host.\n",
        ),
        ("app/icon.txt", KEY_LINE),  # One line alone can be anything.
        ("app/id.py", "sha = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'\n"),
    ],
)
def test_ordinary_files_are_kept(path: str, text: str) -> None:
    assert not may_hold_secret(path, text)
