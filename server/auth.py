"""Auth: who may write to Vizier. Per-user tokens kept by Vizier itself; no unix group, no shared host secret needed.

A write (scripts, queue, calls, cards) needs a credential in `Authorization: Bearer <token>` or `X-Vizier-Write: <token>`.
Reads stay open. A credential names a user and its roles:
  write     every write endpoint
  approve   POST /approve (the take's sign-off); the user's name is the approver
  owner     write + approve

Where credentials come from (VIZIER_AUTH):
  tokens (default)   Vizier's own token store, $VIZIER_DATA/tokens.json (VIZIER_TOKENS_FILE), mode 0600. Only a sha256 of
                     each token is kept; the token itself is printed once when it is made:
                         python3 server/auth.py add <user> [--role write|approve|owner]
                         python3 server/auth.py list | revoke <user or id>
                     A standalone user does nothing: on the server's first start with no credential configured at all,
                     an owner token is made for the user running it and written to $VIZIER_DATA/owner.token (0600), the
                     way a self-hosted Supabase generates its keys on first boot. `vizier-say` / `vizier-load` read it.
  module:<file.py>   a connector pack: a Python file with authenticate(headers) -> {"user": str, "roles": [str]} | None.
                     A tenant keeps its own (SSO, a vault, a shared secret) outside this repo; see examples/auth-pack.
  off                no writer at all: the server is read-only.

VIZIER_WRITE_SECRET_FILE (legacy): a file holding one shared secret, accepted in X-Vizier-Write as user "shared" with
role write, next to whatever VIZIER_AUTH says. Any path and any owner works; nothing checks a group.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

ROLES = ("write", "approve", "owner")
_CACHE: dict = {"key": None, "tokens": []}
_PACKS: dict = {}


def data_dir() -> Path:
    return Path(os.environ.get("VIZIER_DATA") or Path.home() / ".vizier").expanduser()


def tokens_path() -> Path:
    return Path(os.environ.get("VIZIER_TOKENS_FILE") or data_dir() / "tokens.json").expanduser()


def owner_token_path() -> Path:
    return data_dir() / "owner.token"


def mode() -> str:
    v = (os.environ.get("VIZIER_AUTH") or "tokens").strip()
    return v if v.startswith("module:") else v.lower()


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- the token store

def load_tokens() -> list[dict]:
    """The store's rows, re-read when the file changes (a revoke takes effect on the next request)."""
    p = tokens_path()
    try:
        st = p.stat()
    except OSError:
        return []
    key = (str(p), st.st_mtime_ns, st.st_size)
    if _CACHE["key"] != key:
        try:
            rows = json.loads(p.read_text()).get("tokens", [])
        except (OSError, ValueError, AttributeError):
            rows = []
        _CACHE.update(key=key, tokens=[r for r in rows if isinstance(r, dict) and r.get("hash") and r.get("user")])
    return _CACHE["tokens"]


def _save(rows: list[dict]) -> None:
    p = tokens_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"tokens": rows}, f, indent=1)
    os.replace(tmp, p)
    _CACHE["key"] = None


def clean_user(user: str) -> str:
    u = re.sub(r"[^\w.@-]", "", user or "")[:32]
    if not u:
        raise ValueError("a user name needs letters, digits, '.', '@' or '-'")
    return u


def add_token(user: str, role: str = "write") -> tuple[str, dict]:
    """Make a token for `user`. Returns (token, row); only the row (with the token's sha256) is stored."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    token = "vz_" + secrets.token_urlsafe(32)
    row = {"id": secrets.token_hex(4), "user": clean_user(user), "roles": [role], "hash": digest(token), "created": time.time()}
    _save(load_tokens() + [row])
    return token, row


def revoke(who: str) -> int:
    rows = load_tokens()
    keep = [r for r in rows if r["user"] != who and r.get("id") != who]
    if len(keep) != len(rows):
        _save(keep)
    return len(rows) - len(keep)


def ensure_owner_token(secret_file: str | None = None) -> Path | None:
    """First start of a standalone server: no credential of any kind is configured, so make one owner token for the user
    running it, in $VIZIER_DATA/owner.token (0600). Returns its path when one was made, else None. Never overwrites."""
    if mode() != "tokens" or load_tokens() or legacy_secret(secret_file):
        return None
    p = owner_token_path()
    if p.exists():
        return None
    token, _ = add_token(os.environ.get("USER") or "owner", "owner")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return p


# ---------------------------------------------------------------- legacy shared secret + connector packs

def legacy_secret(secret_file: str | None = None) -> str:
    f = os.environ.get("VIZIER_WRITE_SECRET_FILE", "") if secret_file is None else secret_file
    try:
        return Path(f).expanduser().read_text().strip() if f else ""
    except OSError:
        return ""


def _pack(path: str):
    p = Path(path).expanduser()
    st = p.stat()
    key = (str(p), st.st_mtime_ns)
    if key not in _PACKS:
        spec = importlib.util.spec_from_file_location(f"vizier_auth_pack_{abs(hash(str(p)))}", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not callable(getattr(mod, "authenticate", None)):
            raise ValueError(f"{p}: an auth pack needs authenticate(headers)")
        _PACKS[key] = mod
    return _PACKS[key]


# ---------------------------------------------------------------- the check

def presented(headers) -> list[str]:
    out = []
    a = (headers.get("Authorization") or "").strip()
    if a.lower().startswith("bearer "):
        out.append(a[7:].strip())
    w = (headers.get("X-Vizier-Write") or "").strip()
    if w:
        out.append(w)
    return [t for t in out if t]


def identify(headers, secret_file: str | None = None) -> dict | None:
    """The caller's {"user", "roles", "via"}, or None. `headers` is any mapping (aiohttp's CIMultiDict works).
    `secret_file` overrides VIZIER_WRITE_SECRET_FILE for the legacy shared secret."""
    m = mode()
    given = presented(headers)
    if m == "off":
        return None
    if m.startswith("module:"):
        try:
            r = _pack(m[7:].strip()).authenticate(headers)
        except Exception:  # noqa: BLE001 -- a broken pack must refuse, never let a write through
            r = None
        if isinstance(r, dict) and r.get("user"):
            return {"user": clean_user(str(r["user"])), "roles": list(r.get("roles") or ["write"]), "via": "module"}
    elif given:
        rows = load_tokens()
        for t in given:
            d = digest(t)
            for r in rows:
                if hmac.compare_digest(d, r["hash"]):
                    return {"user": r["user"], "roles": list(r.get("roles") or ["write"]), "via": "token", "id": r.get("id")}
    sec = legacy_secret(secret_file)
    w = (headers.get("X-Vizier-Write") or "").strip()
    if sec and w and hmac.compare_digest(w, sec):
        return {"user": "shared", "roles": ["write"], "via": "secret"}
    return None


def can(headers, role: str, secret_file: str | None = None) -> bool:
    who = identify(headers, secret_file)
    return bool(who) and (role in who["roles"] or "owner" in who["roles"])


def enabled(secret_file: str | None = None) -> bool:
    """True when some writer can exist (the /state field write_enabled)."""
    m = mode()
    if m == "off":
        return False
    if m.startswith("module:"):
        return True
    return bool(load_tokens()) or bool(legacy_secret(secret_file))


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="auth.py", description="Vizier's per-user write tokens ($VIZIER_DATA/tokens.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="make a token for a user; printed once")
    a.add_argument("user")
    a.add_argument("--role", default="write", choices=ROLES)
    sub.add_parser("list", help="users, roles and ids (never the tokens)")
    r = sub.add_parser("revoke", help="remove every token of a user, or one token by id")
    r.add_argument("who")
    x = ap.parse_args(argv)
    if x.cmd == "add":
        token, row = add_token(x.user, x.role)
        print(token)
        print(f"user {row['user']} role {x.role} id {row['id']} -> {tokens_path()}", file=sys.stderr)
    elif x.cmd == "list":
        for row in load_tokens():
            print(f"{row.get('id', '?')}\t{row['user']}\t{','.join(row.get('roles') or [])}\t"
                  f"{time.strftime('%Y-%m-%d', time.localtime(row.get('created', 0)))}")
    else:
        n = revoke(x.who)
        print(f"revoked {n}")
        return 0 if n else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
