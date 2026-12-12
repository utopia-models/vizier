"""An example auth connector pack: VIZIER_AUTH=module:/path/to/shared_secret.py

A pack is a Python file with authenticate(headers) -> {"user": str, "roles": [str]} | None. Vizier calls it on every write
with the request's headers (a case-insensitive mapping); None refuses. Roles: write, approve, owner.

This one is the shape a tenant with an existing shared secret (one file every writer on the box can read) keeps while it
moves its writers to per-user tokens: the caller names itself in X-Vizier-Who and proves it with the secret in
X-Vizier-Write. Keep a real pack outside this repo (the tenant's own repo) and point VIZIER_AUTH at it.
"""
import hmac
import os
from pathlib import Path


def authenticate(headers):
    f = os.environ.get("AUTH_PACK_SECRET_FILE", "")
    try:
        secret = Path(f).expanduser().read_text().strip() if f else ""
    except OSError:
        return None
    got = (headers.get("X-Vizier-Write") or "").strip()
    if not (secret and got and hmac.compare_digest(got, secret)):
        return None
    return {"user": headers.get("X-Vizier-Who") or "shared", "roles": ["write"]}
