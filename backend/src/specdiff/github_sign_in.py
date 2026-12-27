"""Let GitHub say who someone is (OAuth 2 with PKCE).

No permission is asked for. The token that GitHub gives is used for one question, "who is this?",
and is then forgotten: it is never stored, logged or returned.
"""

import base64
import hashlib
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx2
from pydantic import BaseModel, Field, SecretStr, ValidationError

from specdiff.github import UNREACHABLE, Account, GitHubError

_TIMEOUT = httpx2.Timeout(10)
_JSON = {"Accept": "application/json"}


class _Token(BaseModel):
    access_token: SecretStr = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class GitHubSignIn:
    client_id: str
    client_secret: SecretStr
    public_url: str  # Where people open SpecDiff, without a slash at the end.
    first_admin: str
    web: str
    api: str

    @property
    def is_https(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def _return_to(self) -> str:
        return f"{self.public_url}/api/sign-in/callback"

    def address(self, state: str, verifier: str) -> str:
        """Where to send someone. GitHub sends them back with `state` and a code."""
        digest = hashlib.sha256(verifier.encode()).digest()
        query = {
            "client_id": self.client_id,
            "redirect_uri": self._return_to,
            "state": state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        return f"{self.web}/login/oauth/authorize?{urlencode(query)}"

    def identify(self, code: str, verifier: str) -> Account:
        """Ask GitHub whom this code is for. It works once, and only with our secret."""
        try:
            with httpx2.Client(timeout=_TIMEOUT, follow_redirects=False) as client:
                answer = client.post(
                    f"{self.web}/login/oauth/access_token",
                    headers=_JSON,
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret.get_secret_value(),
                        "code": code,
                        "redirect_uri": self._return_to,
                        "code_verifier": verifier,
                    },
                )
                token = _Token.model_validate_json(answer.content).access_token
                answer = client.get(
                    f"{self.api}/user",
                    headers=_JSON | {"Authorization": f"Bearer {token.get_secret_value()}"},
                )
            if answer.status_code != 200:
                raise GitHubError(UNREACHABLE, 0)
            return Account.model_validate_json(answer.content)
        except httpx2.HTTPError:
            raise GitHubError(UNREACHABLE, 0) from None
        except ValidationError:
            # Not `from`: the error could show what GitHub answered.
            raise GitHubError("GitHub did not confirm who this is.") from None
