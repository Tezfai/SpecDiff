"""Prove to GitHub that a request comes from SpecDiff's GitHub App.

The private key signs a short statement (a JSON Web Token). With it, GitHub gives out a token that
reads one repository for an hour at most. Neither is ever stored, logged or sent anywhere else.
"""

import base64
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr

_EARLIER = 60  # Seconds. The clocks of two computers are never quite the same.
_VALID = 540  # Seconds. GitHub accepts at most 600.


class PrivateKeyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class GitHubApp:
    issuer: str  # The client ID or the app ID.
    key: rsa.RSAPrivateKey = field(repr=False)

    def statement(self) -> SecretStr:
        now = int(time.time())
        claims = {"iat": now - _EARLIER, "exp": now + _VALID, "iss": self.issuer}
        text = b".".join(_encode(json.dumps(x).encode()) for x in ({"alg": "RS256"}, claims))
        signature = self.key.sign(text, padding.PKCS1v15(), hashes.SHA256())
        return SecretStr((text + b"." + _encode(signature)).decode())


def read_app(issuer: str, path: Path) -> GitHubApp:
    """The errors never show what is in the file."""
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except OSError:
        raise PrivateKeyError(f"The private key of the GitHub App is not at {path}.") from None
    except (ValueError, TypeError):
        raise PrivateKeyError(f"{path} is not a private key from GitHub.") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise PrivateKeyError(f"{path} is not a private key from GitHub.")
    return GitHubApp(issuer, key)


def _encode(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data).rstrip(b"=")
