"""Local credential lookup and protected terminal prompting."""

import warnings
from getpass import GetPassWarning, getpass

from backend.core.paths import ROOT


class QuoteCheckError(Exception):
    """A fixed, credential-free diagnostic for the terminal and log."""

def secret(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        value = getpass(prompt).strip()
    if not value:
        raise QuoteCheckError("Missing credential.")
    return value


def local_credential(key, prompt, path=ROOT / ".env", *, allow_prompt=True):
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == key and value.strip():
                value = value.strip()
                if value.startswith("REPLACE_WITH_"):
                    raise QuoteCheckError(f"Configure {key} in the local .env before connecting.")
                return value
    if not allow_prompt:
        raise QuoteCheckError(f"Configure {key} in the local .env before connecting.")
    return secret(prompt)
