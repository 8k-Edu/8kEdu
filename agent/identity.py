"""Who is calling: a verified Supabase access token, and the email allowlists that decide
who counts as an operator. The browser may send a token, never an identity."""
import json
import os
from typing import Any
from urllib.request import Request, urlopen


def bearer(authorization: str | None) -> str:
    if not isinstance(authorization, str):
        return ""
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def verify_token(token: str, timeout: float = 10) -> dict[str, Any] | None:
    """The user behind a Supabase access token, or None when it is missing or rejected."""
    if not token:
        return None
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    publishable_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not base_url or not publishable_key:
        return None
    request = Request(
        f"{base_url}/auth/v1/user",
        headers={"apikey": publishable_key, "Authorization": f"Bearer {token}"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            user = json.loads(response.read())
    except Exception:  # noqa: BLE001 - an unreachable verifier means no identity, not trust
        return None
    uid = user.get("id")
    if not uid:
        return None
    return {
        "uid": uid,
        "handle": f"auth-{uid}",
        "email": (user.get("email") or "").lower(),
        "is_anonymous": bool(user.get("is_anonymous")),
    }


def verify(authorization: str | None, timeout: float = 10) -> dict[str, Any] | None:
    return verify_token(bearer(authorization), timeout=timeout)


def allowlist(var: str) -> set[str]:
    return {entry.strip().lower() for entry in os.environ.get(var, "").split(",") if entry.strip()}


def on_list(email: str, var: str) -> bool:
    """An entry is either a whole address or a domain written `@example.com`. An unset list
    admits nobody: sign-up is open, so authentication alone is never a privilege."""
    email = (email or "").lower()
    if not email:
        return False
    return any(email == entry or (entry.startswith("@") and email.endswith(entry))
               for entry in allowlist(var))


def is_operator(identity: dict[str, Any]) -> bool:
    email = identity.get("email", "")
    return on_list(email, "KEDU_ADMINS") or on_list(email, "KEDU_TEAM")
