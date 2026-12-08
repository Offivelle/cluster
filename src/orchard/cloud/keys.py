"""API keys for cloud AI, kept in the macOS Keychain (never in a settings file)."""

from __future__ import annotations

PROVIDERS = ("anthropic", "openai")
_SERVICE = "orchard"


def get(provider: str) -> str | None:
    import keyring

    try:
        return keyring.get_password(_SERVICE, provider) or None
    except Exception:  # no Keychain available (tests, headless): behave as "not set"
        return None


def set_key(provider: str, key: str | None) -> None:
    import keyring

    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider}")
    if key:
        keyring.set_password(_SERVICE, provider, key)
    else:
        try:
            keyring.delete_password(_SERVICE, provider)
        except keyring.errors.PasswordDeleteError:
            pass
