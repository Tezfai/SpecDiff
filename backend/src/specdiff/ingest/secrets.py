"""Recognize files that seem to hold passwords or keys, so that they are never sent to a model.

This is a precaution and not a scanner: it cannot find every secret. If in doubt it says yes, which
only means that search by meaning leaves the file out. Text search still finds it.
"""

import re
from pathlib import PurePosixPath

SECRETS_VERSION = "secrets-v1"

_NAMES = re.compile(
    r"""
    \.env(?:\..+)? | .+\.env
    | .+\.(?:pem|key|p12|pfx|jks|keystore|kdbx|ppk|tfstate|tfvars)
    | id_(?:rsa|dsa|ecdsa|ed25519)
    | \.(?:npmrc|pypirc|netrc|htpasswd|pgpass|git-credentials)
    | (?:.*[-_.])?(?:secrets?|credentials?)(?:\.(?:json|ya?ml|toml|ini|txt|properties|env|conf))?
    | (?:.*[-_.])?service[-_]?account.*\.json
    | kubeconfig
    """,
    re.VERBOSE | re.IGNORECASE,
)
_TEMPLATES = re.compile(r".*[-_.](?:example|sample|template|dist)(?:\..+)?", re.IGNORECASE)
_CONTENT = re.compile(
    r"""
    -----BEGIN\ [A-Z ]*PRIVATE\ KEY
    | \b(?:AKIA|ASIA)[0-9A-Z]{16}\b
    | \bgh[pousr]_[A-Za-z0-9]{20,} | \bgithub_pat_\w{20,} | \bglpat-[\w-]{16,}
    | \bsk-[\w-]{20,} | \b[rs]k_live_\w{16,}
    | \bxox[abeprs]-[\w-]{10,}
    | \bAIza[\w-]{30,}
    | \beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+
    # An address with a password, unless it is a usual word of examples.
    | ://[^\s/:@"'<>{}$]+:(?!(?:pass(?:word|wd)?|pwd?|secret|tiger|change-?me|replace-?me|\*+)@)
        [^\s/:@"'<>{}$]{3,}@
    """,
    re.VERBOSE,
)
# password = "h4rd2gue55", API_KEY: 8f14e45fceea167a. The value has letters and digits.
_ASSIGNED = re.compile(
    r"""(?:passw(?:or)?d|passphrase|secret|token|api_?-?key|access_?-?key|private_?-?key|credential)
    [\w-]*["']?\s*(?::=|=>|[:=])\s*
    (?=["']?[^\s"']*\d)(?=["']?[^\s"']*[a-z])
    (?: "[^\s"]{8,}" | '[^\s']{8,}' | [\w+/=.~!@\#%^&*-]{8,}\s*(?:[,;)}\]]|\#|//|$) )""",
    re.VERBOSE | re.IGNORECASE | re.MULTILINE,
)
_LONG_CODE = re.compile(r"^(?:\s*[A-Za-z0-9+/=]{60,}\s*(?:\n|\Z)){2}", re.MULTILINE)


def may_hold_secret(path: str, text: str) -> bool:
    """`text` must be the whole file, because a secret can cross the border of two pieces."""
    name = PurePosixPath(path).name
    if _NAMES.fullmatch(name) and not _TEMPLATES.fullmatch(name):
        return True
    return any(pattern.search(text) for pattern in (_CONTENT, _ASSIGNED, _LONG_CODE))
